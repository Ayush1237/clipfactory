"""Everything the Telegram bot can do, as plain functions (testable without Telegram).
Each returns a short human message; the bot decides how to show it."""
from __future__ import annotations

import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import approvals, db, safety, settings
from .models import MANUAL_PRIORITY, RIGHTS_BASIS
from .util import iso, parse_iso, utcnow

YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^ ]*&)?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})")
COUNT = re.compile(r"\b(\d{1,2})\s*(?:reels?|clips?|videos?|shorts?)\b", re.I)
RIGHTS_LABEL = {"permission": "🤝 Creator gave permission", "own": "🎮 My own video",
                "clipping_campaign": "💰 Clipping campaign", "cc_by": "📜 Creative Commons"}
STATUS_WORDS = {"new": "waiting", "approved": "waiting to download", "downloading": "downloading",
                "downloaded": "finding the best moments", "scouted": "editing reels", "mined": "editing reels",
                "transcribed": "finding the best moments", "done": "done", "failed": "failed", "rejected": "stopped"}


# ------------------------------------------------------------------------------------------------ links
def parse_link(text: str) -> dict | None:
    m = YT_ID.search(text or "")
    if not m:
        return None
    c = COUNT.search(text)
    return {"video_id": m.group(1), "url": f"https://www.youtube.com/watch?v={m.group(1)}",
            "live_hint": "/live/" in text or bool(re.search(r"\blive\b", text, re.I)),
            "count": int(c.group(1)) if c else None}


def probe(url: str) -> dict:
    """Title / channel / length / live state, without downloading (2-10 s). {} if YouTube can't be reached."""
    try:
        import yt_dlp

        from .stages.download import deno_path
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "socket_timeout": 20}
        dp = deno_path()
        if dp:
            opts["js_runtimes"] = {"deno": {"path": dp}}
        with yt_dlp.YoutubeDL(opts) as y:
            i = y.extract_info(url, download=False) or {}
        return {"title": i.get("title") or "", "channel": i.get("channel") or i.get("uploader") or "",
                "duration": float(i.get("duration") or 0), "live": i.get("live_status") == "is_live",
                "upcoming": i.get("live_status") == "is_upcoming"}
    except Exception as e:
        return {"error": str(e)[:200]}


def search(query: str, n: int = 6) -> list[dict]:
    """YouTube search without an API key (yt-dlp ytsearch). Newest/most relevant first, as YouTube ranks them."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as y:
        res = y.extract_info(f"ytsearch{int(n)}:{query}", download=False) or {}
    out = []
    for e in res.get("entries") or []:
        if not e or not e.get("id") or len(str(e.get("id"))) != 11:
            continue
        out.append({"video_id": e["id"], "title": e.get("title") or "", "channel": e.get("channel") or
                    e.get("uploader") or "", "duration": float(e.get("duration") or 0),
                    "views": int(e.get("view_count") or 0), "live": e.get("live_status") == "is_live",
                    "channel_id": e.get("channel_id") or ""})
    return out


def fmt_views(v: int) -> str:
    return f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.0f}K" if v >= 1e3 else str(v)


def fmt_dur(s: float) -> str:
    s = int(s or 0)
    return f"{s // 3600}h {s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m {s % 60:02d}s"


def add_video(ctx, link: dict, rights: str, profile: str | None = None, info: dict | None = None) -> tuple[str, str]:
    """Queue a YouTube video for reels. Returns (kind, message): kind = queued | live | exists | bad."""
    if rights not in RIGHTS_BASIS:
        return "bad", "Pick who owns the content first."
    profile = profile or settings.default_profile(ctx)
    info = info or {}
    title = info.get("title") or link["video_id"]
    if info.get("live") or (link.get("live_hint") and not info.get("duration")):
        from .stages.live import queue_live
        queue_live(ctx, link["url"], profile, rights)
        return "live", (f"🔴 {title} is LIVE.\nI'm recording it now and will post the best moments within minutes "
                        "(I keep checking for 3 hours).")
    old = ctx.db.execute("SELECT * FROM sources WHERE video_id=?", (link["video_id"],)).fetchone()
    if old and old["status"] not in ("rejected", "failed", "new"):
        s = source_summary(ctx, old["id"])
        return "exists", (f"Already have this one: {old['title'] or title}\n{s['line']}\n"
                          "Tap 🔁 Find more to look for moments that weren't used yet.")
    ctx.db.execute(
        "INSERT INTO sources(platform,video_id,url,profile,rights_basis,rights_note,priority,status,title,channel_name,"
        "duration_s) VALUES('youtube',?,?,?,?,?,?,'approved',?,?,?) ON CONFLICT(video_id) DO UPDATE SET "
        "priority=excluded.priority, profile=excluded.profile, rights_basis=excluded.rights_basis, error=NULL, "
        "status='approved'",
        (link["video_id"], link["url"], profile, rights, "telegram", MANUAL_PRIORITY, info.get("title"),
         info.get("channel"), info.get("duration") or None))
    if link.get("count"):
        db.kv_set(ctx.db, f"max_clips:{link['video_id']}", str(link["count"]))
    ctx.db.commit()
    dur = info.get("duration") or 0
    eta = "about 10-20 min" if dur and dur < 1800 else "about 30-90 min" if dur else "a while"
    lines = [f"✅ Added: {title}"]
    if info.get("channel") or dur:
        lines.append(" · ".join(x for x in (info.get("channel"), fmt_dur(dur) if dur else "") if x))
    lines.append(f"Reels: {link['count'] if link.get('count') else 'as many good moments as I find'}")
    lines.append(f"I'll message you when the reels are ready ({eta}).")
    if info.get("upcoming"):
        lines.append("⏳ This stream hasn't started yet. Send the link again once it's live.")
    return "queued", "\n".join(lines)


def source_summary(ctx, sid: int) -> dict:
    s = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    q = lambda sql: ctx.db.execute(sql, (sid,)).fetchone()[0]  # noqa: E731
    clips = q("SELECT COUNT(*) FROM clips WHERE source_id=?")
    ready = q("SELECT COUNT(*) FROM renders r JOIN clips c ON c.id=r.clip_id WHERE c.source_id=? "
              "AND r.status IN ('qa_passed','scheduled','awaiting_approval')")
    posted = q("SELECT COUNT(*) FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id "
               "WHERE c.source_id=? AND p.status='posted'")
    making = q("SELECT COUNT(*) FROM renders r JOIN clips c ON c.id=r.clip_id WHERE c.source_id=? "
               "AND r.status IN ('pending','rendered')") + q("SELECT COUNT(*) FROM clips WHERE source_id=? "
                                                              "AND status='proposed'")
    st = STATUS_WORDS.get(s["status"], s["status"])
    line = f"{st} · {clips} moments · {making} editing · {ready} ready · {posted} posted"
    return {"line": line, "clips": clips, "ready": ready, "posted": posted, "making": making, "row": s}


# ------------------------------------------------------------------------------------------------ approvals
def _render(ctx, rid: int):
    return ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()


def approve(ctx, rid: int, note: str = "✅ Approved · goes out at the next free slot") -> str:
    r = _render(ctx, rid)
    if not r:
        return "That reel no longer exists"
    if r["status"] != "awaiting_approval":
        approvals.close_card(ctx, rid, f"ℹ️ Already {r['status'].replace('_', ' ')}")
        return f"Already {r['status'].replace('_', ' ')}"
    v = json.loads(r["variant"] or "{}")
    v["review"] = v.get("review") or {"score": 10, "by": "owner"}  # you approved it: the AI reviewer won't veto it
    ctx.db.execute("UPDATE renders SET status='qa_passed', variant=? WHERE id=? AND status='awaiting_approval'",
                   (json.dumps(v), rid))
    ctx.db.commit()
    approvals.close_card(ctx, rid, note)
    return "Approved ✅"


def reject(ctx, rid: int) -> str:
    r = _render(ctx, rid)
    if not r:
        return "That reel no longer exists"
    if r["status"] not in ("awaiting_approval", "qa_passed", "scheduled"):
        approvals.close_card(ctx, rid, f"ℹ️ Already {r['status'].replace('_', ' ')}")
        return f"Already {r['status'].replace('_', ' ')}"
    for p in ctx.db.execute("SELECT id FROM posts WHERE render_id=? AND status IN ('queued','staged')", (rid,)):
        skip_post(ctx, p["id"], close=False)
    ctx.db.execute("UPDATE renders SET status='rejected' WHERE id=?", (rid,))
    ctx.db.commit()
    approvals.close_card(ctx, rid, "❌ Rejected")
    return "Rejected ❌"


def approve_all(ctx) -> int:
    rows = ctx.db.execute("SELECT id FROM renders WHERE status='awaiting_approval'").fetchall()
    for r in rows:
        approve(ctx, r["id"], "✅ Approved (approve all)")
    return len(rows)


# ------------------------------------------------------------------------------------------------ posting
def _acc(ctx, acc_id: str) -> dict | None:
    return next((a for a in ctx.cfg.get("accounts", []) if a["id"] == acc_id), None)


def _cancel_timer(ctx, pid: int) -> str | None:
    """Cancel a cloud timer (staged post). Returns an error text or None."""
    from .stages import prestage
    st = json.loads(db.kv_get(ctx.db, f"prestage:{pid}") or "{}")
    if st.get("job") and prestage.enabled(ctx):
        try:
            from .services.cronjob import CronJobs
            CronJobs(prestage.conf(ctx)["api_key"]).delete(st["job"])
        except Exception as e:
            return str(e)[:150]
    db.kv_set(ctx.db, f"prestage:{pid}", "")
    return None


def skip_post(ctx, pid: int, close: bool = True) -> str:
    """⏭ Later: take the reel out of its slot; it goes back on the shelf and is planned again from tomorrow."""
    p = ctx.db.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    if not p or p["status"] not in ("queued", "staged"):
        return "That post isn't waiting any more"
    if p["status"] == "staged":
        err = _cancel_timer(ctx, pid)
        if err:
            return f"⚠️ Couldn't cancel its cloud timer: {err}"
    ctx.db.execute("DELETE FROM posts WHERE id=?", (pid,))  # one post row per reel: free it for re-planning
    r = _render(ctx, p["render_id"])
    if r and r["status"] == "scheduled":
        v = json.loads(r["variant"] or "{}")
        tz = ZoneInfo(ctx.cfg.get("timezone", "Asia/Kolkata"))
        tomorrow = (utcnow().astimezone(tz) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        v["not_before"] = iso(tomorrow)
        ctx.db.execute("UPDATE renders SET status='qa_passed', variant=? WHERE id=?", (json.dumps(v), r["id"]))
    ctx.db.commit()
    return f"⏭ Moved #{p['render_id']} out of today. It will be planned again from tomorrow."


def post_now(ctx, rid: int | None = None) -> tuple[bool, str]:
    """Move a reel (or the next one in the queue) to right now. Returns (kick_publisher, message)."""
    if settings.paused(ctx):
        return False, "⏸ Posting is paused. Tap ▶️ Resume first."
    now = utcnow()
    if rid is None:
        p = ctx.db.execute("SELECT * FROM posts WHERE status IN ('queued','staged') ORDER BY scheduled_at LIMIT 1"
                           ).fetchone()
        if not p:
            r = ctx.db.execute("SELECT * FROM renders WHERE status='qa_passed' ORDER BY id LIMIT 1").fetchone()
            if not r:
                return False, "Nothing ready to post yet. Send me a YouTube link to make reels."
            rid = r["id"]
        else:
            rid = p["render_id"]
    r = _render(ctx, rid)
    if not r:
        return False, "That reel no longer exists"
    done = ctx.db.execute("SELECT permalink FROM posts WHERE render_id=? AND status='posted'", (rid,)).fetchone()
    if done:
        return False, f"Already posted: {done['permalink']}"
    if r["status"] == "awaiting_approval":
        approve(ctx, rid, "⚡ Approved · posting now")
    elif r["status"] not in ("qa_passed", "scheduled"):
        return False, f"Can't post #{rid}: it is {r['status'].replace('_', ' ')}"
    v = json.loads(_render(ctx, rid)["variant"] or "{}")
    v["notify_on_post"] = True  # you asked for it: send the link when it's live
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(v), rid))
    p = ctx.db.execute("SELECT * FROM posts WHERE render_id=?", (rid,)).fetchone()  # one row per reel
    if p and p["status"] == "posting":
        return False, "It is being posted right now"
    if p and p["status"] == "staged":
        err = _cancel_timer(ctx, p["id"])
        if err:
            return False, f"⚠️ Couldn't cancel its cloud timer: {err}"
    if p:
        ctx.db.execute("UPDATE posts SET status='queued', scheduled_at=?, next_try_at=NULL, error=NULL WHERE id=?",
                       (iso(now), p["id"]))
        ctx.db.execute("UPDATE renders SET status='scheduled' WHERE id=?", (rid,))
    else:
        acc = _acc(ctx, r["account_id"])
        if not acc:
            return False, f"Account {r['account_id']} is not in config any more"
        ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                       (rid, acc["id"], acc["platform"], iso(now)))
        ctx.db.execute("UPDATE renders SET status='scheduled' WHERE id=?", (rid,))
    ctx.db.commit()
    return True, f"⚡ Posting #{rid} now. I'll send the link when it's live (1-3 min)."


def rerender(ctx, rid: int, hook: str | None = None, look: str | None = None, edits: dict | None = None,
             note: str | None = None) -> str:
    """Re-edit a reel with your heading or another colour look; a fresh preview comes back for approval."""
    r = _render(ctx, rid)
    if not r:
        return "That reel no longer exists"
    if r["status"] in ("posted", "pending", "rendered"):
        return "It's already posted" if r["status"] == "posted" else "It's being edited right now"
    for p in ctx.db.execute("SELECT id FROM posts WHERE render_id=? AND status IN ('queued','staged')", (rid,)):
        skip_post(ctx, p["id"])
    v = json.loads(r["variant"] or "{}")
    if edits is not None:  # owner edits from the 🛠 Edit menu / words / voice: the full, merged set
        e = dict(edits)
        if hook:
            e["hook"] = safety.mask(" ".join(hook.split())[:90])
        v["edits"] = e
        if e.get("hook"):
            v["hook_override"] = e["hook"]
        if e.get("look"):
            v["look"] = e["look"]
        note = note or "🛠 Re-editing with your changes"
    elif hook:
        v["hook_override"] = safety.mask(" ".join(hook.split())[:90])
        e = dict(v.get("edits") or {})
        e["hook"] = v["hook_override"]
        v["edits"] = e
        note = f"✏️ Re-editing with heading: {v['hook_override']}"
    else:
        from .v2 import looks
        names = list(looks.LOOKS)
        v["look"] = look or settings.cycle(names, v.get("look"))
        e = dict(v.get("edits") or {})
        e["look"] = v["look"]
        v["edits"] = e
        note = f"🎨 Re-editing with colour look: {v['look']}"
    v.update({"ask_again": True, "owner_edit": True})
    for k in ("review", "approval_sent", "approval_msg_closed"):
        v.pop(k, None)
    approvals.close_card(ctx, rid, note + " · new preview coming")
    ctx.db.execute("UPDATE renders SET status='pending', variant=? WHERE id=?", (json.dumps(v), rid))
    ctx.db.execute("UPDATE clips SET status='proposed' WHERE id=?", (r["clip_id"],))
    ctx.db.commit()
    return note + ". New preview in a few minutes."


# ------------------------------------------------------------------------------------------------ videos
def stop_source(ctx, sid: int) -> str:
    s = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if not s:
        return "Not found"
    n = 0
    for p in ctx.db.execute("""SELECT p.id FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c
                               ON c.id=r.clip_id WHERE c.source_id=? AND p.status IN ('queued','staged')""", (sid,)):
        skip_post(ctx, p["id"])
        n += 1
    ctx.db.execute("""UPDATE renders SET status='rejected' WHERE clip_id IN
                      (SELECT id FROM clips WHERE source_id=?) AND status IN
                      ('pending','rendered','qa_passed','scheduled','awaiting_approval')""", (sid,))
    ctx.db.execute("UPDATE clips SET status='rejected' WHERE source_id=? AND status='proposed'", (sid,))
    ctx.db.execute("UPDATE sources SET status='rejected' WHERE id=?", (sid,))
    ctx.db.commit()
    return f"🛑 Stopped {s['title'] or s['video_id']}. {n} planned posts cancelled. Already-posted reels stay."


def rescan_source(ctx, sid: int) -> str:
    s = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if not s:
        return "Not found"
    ctx.db.execute("UPDATE sources SET status='approved', error=NULL, priority=? WHERE id=?", (MANUAL_PRIORITY, sid))
    ctx.db.commit()
    return f"🔁 Looking for more moments in {s['title'] or s['video_id']} (ones already used are skipped)."


# ------------------------------------------------------------------------------------------------ views data
def queue_rows(ctx, limit: int = 8):
    return ctx.db.execute("""SELECT p.id pid, p.status, p.scheduled_at, p.account_id, r.id rid, r.title,
        c.hook_text, c.features FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id
        WHERE p.status IN ('queued','staged','posting') ORDER BY p.scheduled_at LIMIT ?""", (limit,)).fetchall()


def when(ctx, ts: str) -> str:
    tz = ZoneInfo(ctx.cfg.get("timezone", "Asia/Kolkata"))
    t = parse_iso(ts).astimezone(tz)
    today = utcnow().astimezone(tz).date()
    day = "today" if t.date() == today else "tomorrow" if t.date() == today + timedelta(days=1) else f"{t:%d %b}"
    return f"{day} {t:%H:%M}"


def short(text: str, n: int = 38) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"
