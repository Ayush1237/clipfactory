"""prestage ("cloud posting"): reels go live at their slots even when the laptop is OFF. No server, no card.

While the laptop is online it uploads the next ~22 h of scheduled reels to Instagram as ready-but-unpublished
containers (Instagram keeps a container 24 h), and asks cron-job.org (free hosted timer) to send the one tiny
"publish" request at each slot. When the laptop is back it reconciles: marks posts done, publishes anything the timer
missed, re-queues expired ones. /pause cancels all pending timers.

Setup: free account at cron-job.org -> Settings -> API key -> put CRONJOB_API_KEY=... in .env (GO.bat step 8)."""
from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .. import db, media_check, netcheck
from ..context import Ctx
from ..services import telegram
from ..services.cronjob import CronError, CronJobs
from .publish import _note_dropped, ig_extras
from ..services.instagram import IG, IGError
from ..util import iso, parse_iso, utcnow


def conf(ctx: Ctx) -> dict:
    c = dict(ctx.cfg.get("cloud_publish") or {})
    c["api_key"] = os.environ.get("CRONJOB_API_KEY") or c.get("api_key") or ""
    c["on"] = bool(c.get("enabled", True)) and bool(c["api_key"])
    return c


def enabled(ctx: Ctx) -> bool:
    return conf(ctx)["on"]


def _kv(ctx: Ctx, pid: int) -> dict:
    return json.loads(db.kv_get(ctx.db, f"prestage:{pid}") or "{}")


def _acc(ctx: Ctx, account_id: str) -> dict | None:
    return next((a for a in ctx.cfg.get("accounts", []) if a["id"] == account_id), None)


def stage_upcoming(ctx: Ctx, c: dict) -> int:
    now = utcnow()
    lo = iso(now + timedelta(minutes=float(c.get("min_lead_min", 15))))
    hi = iso(now + timedelta(hours=min(float(c.get("ahead_hours", 22)), 23)))
    rows = ctx.db.execute("""SELECT * FROM posts WHERE status='queued' AND platform='instagram' AND remote_id IS NULL
        AND scheduled_at>=? AND scheduled_at<=? ORDER BY scheduled_at LIMIT ?""",
                          (lo, hi, int(c.get("max_per_run", 6)))).fetchall()
    if not rows:
        return 0
    cj = CronJobs(c["api_key"])
    tz = ctx.cfg.get("timezone", "Asia/Kolkata")
    staged = []
    for p in rows:
        r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (p["render_id"],)).fetchone()
        acc = _acc(ctx, p["account_id"])
        if not r or not acc or not r["path"] or not Path(r["path"]).exists():
            continue
        try:
            variant = json.loads(r["variant"] or "{}")
            if media_check.ig_problems(Path(r["path"])):
                media_check.ig_safe_transcode(Path(r["path"]))
            ig = IG(ctx, acc)
            container = ig.create_reel_resumable(Path(r["path"]), r["caption"] or "",
                                                 thumb_offset_ms=variant.get("cover_offset_ms"),
                                                 collaborators=variant.get("collaborators"), trial=bool(variant.get("trial")),
                                                 **ig_extras(ctx, variant))
            _note_dropped(ctx, ig)
            ig.wait(container, timeout_s=900)
            when = parse_iso(p["scheduled_at"]).astimezone(ZoneInfo(tz))
            url = f"{ig.host}/{ig.ver}/{ig.user_id}/media_publish"
            job = cj.create_once(when, tz, url, urlencode({"creation_id": container, "access_token": ig.token}),
                                 title=f"ClipFactory post {p['id']} {acc['id']}")
            db.kv_set(ctx.db, f"prestage:{p['id']}", json.dumps({"container": container, "job": job,
                                                                  "at": iso(utcnow())}))
            ctx.db.execute("UPDATE posts SET status='staged', error=NULL WHERE id=?", (p["id"],))
            ctx.db.commit()
            staged.append(when.strftime("%H:%M"))
        except Exception as e:
            ctx.log.warning("prestage post %s: %s", p["id"], str(e)[:300])
            if netcheck.is_network_error(e):
                break
            # stays 'queued': the normal publish stage posts it at its slot if the laptop is on
    if staged:
        telegram.send(f"☁️ {len(staged)} reels uploaded ahead ({', '.join(staged)}). They go live at those times "
                      f"even if the laptop is off.")
    return len(staged)


def _mark_posted(ctx: Ctx, p, media_id: str, perma: str, via: str) -> None:
    ctx.db.execute("UPDATE posts SET status='posted', posted_at=?, remote_id=?, permalink=?, error=NULL WHERE id=?",
                   (p["scheduled_at"] if via == "cloud" else iso(utcnow()), media_id, perma, p["id"]))
    ctx.db.execute("UPDATE renders SET status='posted' WHERE id=?", (p["render_id"],))
    ctx.db.commit()
    db.kv_set(ctx.db, f"prestage:{p['id']}", "")
    if __import__("clipfactory.settings", fromlist=["x"]).notify_each_post(ctx):
        telegram.send(f"✅ {p['account_id']}: {perma or media_id}" + (" (cloud timer)" if via == "cloud" else ""))


def reconcile(ctx: Ctx, c: dict) -> int:
    grace = timedelta(minutes=float(c.get("grace_min", 10)))
    rows = ctx.db.execute("SELECT * FROM posts WHERE status='staged' AND scheduled_at<=?",
                          (iso(utcnow() - grace),)).fetchall()
    n = 0
    cj = None
    for p in rows:
        st = _kv(ctx, p["id"])
        acc = _acc(ctx, p["account_id"])
        r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (p["render_id"],)).fetchone()
        if not acc or not st.get("container"):
            ctx.db.execute("UPDATE posts SET status='queued', attempts=attempts+1, error='staging lost' WHERE id=?",
                           (p["id"],))
            continue
        try:
            ig = IG(ctx, acc)
            code = ig._req("GET", st["container"], fields="status_code,status").get("status_code")
            if code == "PUBLISHED":
                m = next((m for m in ig.recent_media(15)
                          if (m.get("caption") or "")[:80] == ((r["caption"] if r else "") or "")[:80]), {})
                _mark_posted(ctx, p, m.get("id", ""), m.get("permalink", ""), "cloud")
            elif code == "FINISHED":  # the timer didn't fire (or failed): publish now
                media_id = ig.publish(st["container"])
                _mark_posted(ctx, p, media_id, ig.permalink(media_id), "laptop")
            elif code in ("EXPIRED", "ERROR"):
                ctx.db.execute("UPDATE posts SET status='queued', attempts=attempts+1, error=? WHERE id=?",
                               (f"staged container {code}", p["id"]))
                db.kv_set(ctx.db, f"prestage:{p['id']}", "")
            else:
                continue  # IN_PROGRESS: check again later
        except IGError as e:
            ctx.log.warning("reconcile post %s: %s", p["id"], str(e)[:200])
            if "does not exist" in str(e).lower() or "unsupported get" in str(e).lower():
                ctx.db.execute("UPDATE posts SET status='queued', attempts=attempts+1, error=? WHERE id=?",
                               (str(e)[:300], p["id"]))
                db.kv_set(ctx.db, f"prestage:{p['id']}", "")
            continue
        try:
            cj = cj or CronJobs(c["api_key"])
            cj.delete(st["job"])
        except Exception:
            pass
        n += 1
    ctx.db.commit()
    return n


def unstage_all(ctx: Ctx) -> int:
    """Cancel every pending cloud timer (used by /pause). Posts go back to the normal queue."""
    c = conf(ctx)
    rows = ctx.db.execute("SELECT id FROM posts WHERE status='staged'").fetchall()
    cj = CronJobs(c["api_key"]) if c["on"] and rows else None
    n = 0
    for p in rows:
        st = _kv(ctx, p["id"])
        try:
            if cj and st.get("job"):
                cj.delete(st["job"])
        except Exception as e:
            ctx.log.warning("could not cancel timer for post %s: %s", p["id"], e)
            continue
        ctx.db.execute("UPDATE posts SET status='queued' WHERE id=?", (p["id"],))
        db.kv_set(ctx.db, f"prestage:{p['id']}", "")
        n += 1
    ctx.db.commit()
    return n


def run(ctx: Ctx) -> int:
    c = conf(ctx)
    if not c["on"] or ctx.dry_run or db.kv_get(ctx.db, "publishing_paused") == "1":
        return 0
    if not netcheck.online():
        return 0
    n = 0
    try:
        n += reconcile(ctx, c)
        n += stage_upcoming(ctx, c)
    except CronError as e:
        telegram.alert("cronjob", f"Cloud posting timer problem: {str(e)[:200]} (check CRONJOB_API_KEY)", 6 * 3600)
    return n
