"""publish: due posts -> Instagram Reels / YouTube Shorts via official APIs. Idempotent, retried, dry-run aware."""
from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path

from .. import db, media_check, netcheck
from ..context import Ctx
from ..services import telegram
from ..services.instagram import IG
from ..services.storage import Storage
from ..services.youtube import QuotaExceeded, YTChannel
from ..util import iso, local_now, parse_iso, utcnow, write_json

BACKOFF_MIN = [5, 20, 60]
TRANSIENT_BACKOFF_MIN = [5, 15, 30, 60, 120, 240]
PROCESSING = ("processingfailederror", "request processing failed", "2207026", "2207001", "2207003", "2207020",
              "container", "video format", "aspect ratio", "unsupported", "media type", "the video file")
AUTH = ("error validating access token", "session has expired", "oauthexception", "'code': 190", '"code": 190',
        "invalid oauth", "access token")
TRANSIENT = ("temporarily", "try again", "please retry", "unexpected error", "is_transient': true",
             "'code': 2,", "'code': 4,", "'code': 17,", "'code': 32,", "'code': 613,", " 500", " 502", " 503",
             "service unavailable", "rate limit")


class Deferred(RuntimeError):
    pass


def classify(e: BaseException) -> str:
    """network | auth | processing | transient | other"""
    if isinstance(e, Deferred):
        return "deferred"
    msg = str(e).lower()
    if netcheck.is_network_error(e) and "container" not in msg:
        return "network"
    if any(m in msg for m in AUTH):
        return "auth"
    if any(m in msg for m in PROCESSING):
        return "processing"
    if any(m in msg for m in TRANSIENT):
        return "transient"
    return "other"


def _replan_stale(ctx: Ctx) -> None:
    """Posts missed by >30 min (laptop asleep, crash) go back to inventory instead of burst-posting."""
    cutoff = iso(utcnow() - timedelta(minutes=30))
    rows = ctx.db.execute("SELECT id, render_id FROM posts WHERE status='queued' AND attempts=0 AND scheduled_at<?",
                          (cutoff,)).fetchall()
    for r in rows:
        ctx.db.execute("DELETE FROM posts WHERE id=?", (r["id"],))
        ctx.db.execute("UPDATE renders SET status='qa_passed' WHERE id=?", (r["render_id"],))
    if rows:
        ctx.db.commit()
        ctx.log.info("re-planned %d stale posts", len(rows))
    # crashed mid-post: retry with attempts+1 so the "did it already go out?" check runs first
    stuck = iso(utcnow() - timedelta(minutes=20))
    ctx.db.execute("UPDATE posts SET status='queued', attempts=attempts+1 WHERE status='posting' AND "
                   "COALESCE(next_try_at, scheduled_at)<?", (stuck,))
    ctx.db.commit()


def first_comment(ctx: Ctx, post, r, br: dict) -> str:
    """Your own rotating comments if set in config, else a credit with the full stream link (good faith with the
    creator, and his fans see you as helping)."""
    if not br.get("first_comment", True):
        return ""
    if br.get("first_comments"):
        return br["first_comments"][post["id"] % len(br["first_comments"])]
    src = ctx.db.execute("SELECT s.url, s.channel_name FROM sources s JOIN clips c ON c.source_id=s.id "
                         "WHERE c.id=?", (r["clip_id"],)).fetchone()
    if not src or not src["channel_name"]:
        return ""
    url = src["url"] if (src["url"] or "").startswith("http") else ""
    return f"🎥 Full stream: {url} · All credit to {src['channel_name']} 🙏".replace("  ", " ").strip()


def _post_ig(ctx: Ctx, post, r, acc: dict, variant: dict) -> tuple[str, str, list[str]]:
    ig = IG(ctx, acc)
    caption = r["caption"] or ""
    if post["attempts"] or post["error"] or variant.get("upload_started"):
        for m in ig.recent_media(10):  # did a previous attempt actually succeed (e.g. net dropped after upload)?
            if (m.get("caption") or "")[:80] == caption[:80]:
                return m["id"], m.get("permalink", ""), []
    used, total = ig.publishing_limit()
    if used >= total:
        raise Deferred(f"IG publishing limit reached ({used}/{total})")
    problems = media_check.ig_problems(Path(r["path"]))
    if problems and problems != ["file missing"]:
        ctx.log.info("post %s: re-encoding for Instagram (%s)", post["id"], ", ".join(problems))
        media_check.ig_safe_transcode(Path(r["path"]))
    elif problems:
        raise RuntimeError(f"render file missing: {r['path']}")
    variant["upload_started"] = iso(utcnow())  # survives re-planning: the next try checks for a duplicate first
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(variant), r["id"]))
    ctx.db.commit()
    st = Storage(ctx)
    if st.configured():  # public URL route (Cloudflare R2), supports a custom cover image
        keys = [f"reels/{post['id']}_{Path(r['path']).name}"]
        url = st.put(Path(r["path"]), keys[0])
        cover_url = None
        if variant.get("cover") and Path(variant["cover"]).exists():
            keys.append(f"covers/{post['id']}.jpg")
            cover_url = st.put(Path(variant["cover"]), keys[1])
        container = ig.create_reel(url, caption, cover_url=cover_url, thumb_offset_ms=variant.get("cover_offset_ms"))
    else:  # default: upload straight from this computer, no R2 / card needed (cover = best frame via thumb_offset)
        keys = []
        container = ig.create_reel_resumable(Path(r["path"]), caption, thumb_offset_ms=variant.get("cover_offset_ms"),
                                             collaborators=variant.get("collaborators"), trial=bool(variant.get("trial")),
                                             **ig_extras(ctx, variant))
        _note_dropped(ctx, ig)
    ig.wait(container)
    media_id = ig.publish(container)
    perma = ig.permalink(media_id)
    br = ctx.cfg.get("branding", {})
    text = first_comment(ctx, post, r, br)
    if text:
        try:
            ig.comment(media_id, text)
        except Exception as e:
            ctx.log.info("IG first comment skipped: %s", e)
    return media_id, perma, keys


def ig_extras(ctx: Ctx, variant: dict) -> dict:
    """Song from Instagram's library, poll or comment prompt for this reel (each can be switched off)."""
    from .. import settings
    out: dict = {}
    au = variant.get("ig_audio")
    if isinstance(au, dict) and au.get("audio_id") and db.kv_get(ctx.db, "ig_audio_off") != "1":
        out["audio"] = au
    mode = settings.poll_mode(ctx)
    poll = variant.get("poll") or []
    if mode == "auto" and isinstance(poll, list) and len(poll) >= 2 and db.kv_get(ctx.db, "ig_poll_off") != "1":
        out["poll"] = [str(o) for o in poll][:4]
    elif mode in ("auto", "prompt") and db.kv_get(ctx.db, "ig_prompt_off") != "1":
        out["comment_prompt"] = True
    return out


def _note_dropped(ctx: Ctx, ig) -> None:
    """Instagram refused an optional extra: stop sending it and tell the owner once."""
    names = {"audio_configuration": ("ig_audio_off", "songs from Instagram's library"),
             "poll_attachment": ("ig_poll_off", "polls"), "is_comment_prompt_used": ("ig_prompt_off", "comment prompts")}
    for k in getattr(ig, "dropped", []) or []:
        if k in names:
            flag, what = names[k]
            db.kv_set(ctx.db, flag, "1")
            telegram.alert(f"igextra:{k}", f"ℹ️ Instagram didn't accept {what} on reels from this connection, so "
                           "ClipFactory posts without them (the post itself went out). /music shows the music options.",
                           30 * 24 * 3600)


def _post_yt(ctx: Ctx, post, r, acc: dict, variant: dict, profile: str) -> tuple[str, str, list[str]]:
    yc = YTChannel(ctx, acc)
    privacy = ctx.cfg.get("youtube", {}).get("force_privacy") or "public"
    tags = [t.lstrip("#") for t in (r["hashtags"] or "").split()]
    vid = yc.upload(Path(r["path"]), r["title"] or "", r["description"] or "", tags, privacy)
    br = ctx.cfg.get("branding", {})
    for name, fn in [
        ("thumbnail", lambda: variant.get("thumb") and yc.set_thumbnail(vid, Path(variant["thumb"]))),
        ("playlist", lambda: br.get("playlists", True) and yc.add_to_playlist(
            yc.ensure_playlist(ctx.cfg["profiles"].get(profile, {}).get("playlist_title", f"{profile} Shorts")), vid)),
        ("comment", lambda: (lambda t: t and yc.comment(vid, t))(first_comment(ctx, post, r, br))),
    ]:
        try:
            fn()
        except QuotaExceeded:
            ctx.log.info("YT %s skipped: quota", name)
        except Exception as e:
            ctx.log.info("YT %s skipped: %s", name, str(e)[:200])
    return vid, f"https://youtube.com/shorts/{vid}", []


def _campaign_log(ctx: Ctx, acc: dict, perma: str, source) -> None:
    day = local_now(ctx.cfg).date().isoformat()
    p = ctx.data / "reports" / f"campaign-{day}.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with p.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "account", "platform", "permalink", "source_url", "channel", "rights_basis"])
        w.writerow([day, acc["id"], acc["platform"], perma, source["url"], source["channel_name"], source["rights_basis"]])


def publish_one(ctx: Ctx, post) -> bool:
    ctx.db.execute("UPDATE posts SET status='posting' WHERE id=?", (post["id"],))
    ctx.db.commit()
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (post["render_id"],)).fetchone()
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (r["clip_id"],)).fetchone()
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (clip["source_id"],)).fetchone()
    acc = next(a for a in ctx.cfg["accounts"] if a["id"] == post["account_id"])
    variant = json.loads(r["variant"] or "{}")
    try:
        if ctx.dry_run:
            out = ctx.data / "outbox" / f"post_{post['id']}_{acc['id']}.json"
            write_json(out, {"post_id": post["id"], "account": acc["id"], "platform": acc["platform"],
                             "video": r["path"], "title": r["title"], "caption": r["caption"],
                             "cover": variant.get("cover"), "scheduled_at": post["scheduled_at"]})
            remote, perma, keys = f"dry-{post['id']}", out.resolve().as_uri(), []
        elif acc["platform"] == "instagram":
            remote, perma, keys = _post_ig(ctx, post, r, acc, variant)
        else:
            remote, perma, keys = _post_yt(ctx, post, r, acc, variant, source["profile"])
        ctx.db.execute("UPDATE posts SET status='posted', posted_at=?, remote_id=?, permalink=?, error=NULL WHERE id=?",
                       (iso(utcnow()), remote, perma, post["id"]))
        ctx.db.execute("UPDATE renders SET status='posted' WHERE id=?", (r["id"],))
        ctx.db.commit()
        if keys:
            db.kv_set(ctx.db, f"r2:{post['id']}", json.dumps({"keys": keys, "at": iso(utcnow())}))
        _campaign_log(ctx, acc, perma, source)
        live = bool(json.loads(clip["features"] or "{}").get("live"))
        if live or variant.get("notify_on_post") or __import__("clipfactory.settings", fromlist=["x"]).notify_each_post(ctx):
            lat = variant.get("live_moment_at")
            extra = ""
            if lat:
                extra = f" (moment→post {int((utcnow() - parse_iso(lat)).total_seconds() // 60)}m)"
            telegram.send(f"{'🔴 ' if live else '✅ '}{acc['id']}: {perma}{extra}")
        ctx.log.info("posted %s -> %s %s", post["id"], acc["id"], perma)
        return True
    except (Deferred, QuotaExceeded) as e:
        nxt = utcnow() + timedelta(hours=1 if isinstance(e, Deferred) else 6)
        ctx.db.execute("UPDATE posts SET status='queued', next_try_at=?, error=? WHERE id=?",
                       (iso(nxt), str(e)[:300], post["id"]))
        ctx.db.commit()
        telegram.alert(f"defer:{acc['id']}", f"{acc['id']}: {e}. Will retry.")
        return False
    except Exception as e:
        return _handle_failure(ctx, post, r, acc, variant, e)


def _requeue(ctx: Ctx, post, minutes: float, err: str, attempts: int | None = None) -> None:
    nxt = utcnow() + timedelta(minutes=minutes)
    ctx.db.execute("UPDATE posts SET status='queued', attempts=COALESCE(?, attempts), next_try_at=?, error=? "
                   "WHERE id=?", (attempts, iso(nxt), err[:500], post["id"]))
    ctx.db.commit()


def _handle_failure(ctx: Ctx, post, r, acc: dict, variant: dict, e: Exception) -> bool:
    kind = classify(e)
    msg = f"{kind}: {str(e)[:450]}"
    if kind == "network":  # internet blip: never counts as an attempt, never fails the post
        netcheck.note(ctx, False)
        ctx.log.warning("publish %s waiting for internet: %s", post["id"], str(e)[:150])
        _requeue(ctx, post, 5, msg)
        return False
    if kind == "auth":
        _requeue(ctx, post, 360, msg)
        telegram.alert(f"auth:{acc['id']}", f"{acc['id']}: Instagram/YouTube login problem - posts are waiting. "
                       f"Re-connect the account (IG_CONNECT.bat). Error: {str(e)[:200]}", 6 * 3600)
        return False
    if kind == "processing" and not variant.get("ig_safe") and acc["platform"] == "instagram":
        try:  # Instagram couldn't process the file: re-encode to the safest spec once and try again soon
            media_check.ig_safe_transcode(Path(r["path"]))
            variant["ig_safe"] = 1
            ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(variant), r["id"]))
            _requeue(ctx, post, 2, msg)
            ctx.log.info("post %s: re-encoded after Instagram processing error, retrying", post["id"])
            return False
        except Exception as te:
            msg += f" | re-encode failed: {str(te)[:150]}"
    attempts = post["attempts"] + 1
    ladder = TRANSIENT_BACKOFF_MIN if kind == "transient" else BACKOFF_MIN
    ctx.log.error("publish %s failed (%s, attempt %d): %s", post["id"], kind, attempts, str(e)[:300])
    if attempts >= len(ladder):
        ctx.db.execute("UPDATE posts SET status='failed', attempts=?, error=? WHERE id=?", (attempts, msg, post["id"]))
        ctx.db.execute("UPDATE renders SET status='failed', error=? WHERE id=?", (msg[:500], r["id"]))
        ctx.db.commit()
        telegram.alert(f"postfail:{post['id']}", f"Post {post['id']} on {acc['id']} failed ({kind}): {str(e)[:250]}\n"
                       f"Send /retry to try failed posts again.", 0)
    else:
        _requeue(ctx, post, ladder[attempts - 1], msg, attempts)
    return False


def run(ctx: Ctx) -> int:
    if db.kv_get(ctx.db, "publishing_paused") == "1":
        return 0
    is_on = ctx.dry_run or netcheck.online()
    netcheck.note(ctx, is_on)
    _replan_stale(ctx)
    if not is_on:
        return 0  # offline: nothing is attempted, nothing fails; stale slots get re-planned when back
    now = iso(utcnow())
    due = ctx.db.execute("SELECT * FROM posts WHERE status='queued' AND scheduled_at<=? AND remote_id IS NULL "
                         "AND (next_try_at IS NULL OR next_try_at<=?) ORDER BY scheduled_at LIMIT 4",
                         (now, now)).fetchall()
    return sum(1 for p in due if publish_one(ctx, p))
