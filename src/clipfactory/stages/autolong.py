"""Automatic long YouTube video after a big stream is done (one per stream, at most one per day).

A stream of 1 hour+ whose reels are all edited (5 or more) gets a "best moments" video: planned from that stream's
moments only, voiced with the free AI voice (or the bot asks you to record each part: Settings), built in 1080p and
uploaded UNLISTED. With /autoapprove on it goes public by itself after the same number of hours unless you delete it;
otherwise it waits for your 🚀 Publish.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .. import db, longvideo, settings
from ..context import Ctx
from ..services import telegram
from ..util import parse_iso, utcnow

MIN_HOURS = 1.0
MIN_CLIPS = 5


def due(ctx: Ctx) -> list:
    """Finished long streams with enough edited reels and no automatic video yet."""
    out = []
    rows = ctx.db.execute("SELECT * FROM sources WHERE status='mined' AND COALESCE(duration_s,0)>=? "
                          "AND length(video_id)=11 ORDER BY id", (MIN_HOURS * 3600,)).fetchall()
    for r in rows:
        if db.kv_get(ctx.db, f"autolong:{r['id']}"):
            continue
        like = r["video_id"].replace("_", "\\_") + "\\_%"
        q = ("SELECT c.status FROM clips c JOIN sources s ON s.id=c.source_id "
             "WHERE (s.id=? OR s.video_id LIKE ? ESCAPE '\\') AND c.status!='rejected'")
        states = [x[0] for x in ctx.db.execute(q, (r["id"], like)).fetchall()]
        if len(states) >= MIN_CLIPS and all(s not in ("proposed", "rendering") for s in states):
            out.append(r)
    return out


def publish_due(ctx: Ctx) -> int:
    """Auto-made videos waiting for review: public after the auto-approve hours (when that's on)."""
    h = settings.auto_approve_hours(ctx)
    if h <= 0:
        return 0
    n = 0
    for job in longvideo.recent(ctx, 10):
        if job.get("auto") and job.get("status") == "review" and job.get("review_at") and \
                utcnow() - parse_iso(job["review_at"]) >= timedelta(hours=h):
            try:
                telegram.send("🤖 " + longvideo.publish(ctx, job) + f" (auto-approved after {h:g} h)")
                n += 1
            except Exception as e:
                ctx.log.warning("auto long publish %s failed: %s", job["id"], e)
    return n


def run(ctx: Ctx) -> int:
    if not settings.auto_long_on(ctx):
        return 0
    publish_due(ctx)
    if not longvideo.yt_account(ctx):
        return 0  # nothing to upload to yet: tried again once YouTube is connected
    today = datetime.now().strftime("%Y%m%d")
    if db.kv_get(ctx.db, f"autolong_day:{today}"):
        return 0
    for row in due(ctx):
        db.kv_set(ctx.db, f"autolong:{row['id']}", "1")
        db.kv_set(ctx.db, f"autolong_day:{today}", "1")
        title = (row["title"] or row["video_id"])[:60]
        job = longvideo.new(ctx, f"{title}: best moments")
        job.update(auto=True, source_vid=row["video_id"])
        longvideo.save(ctx, job)
        err = longvideo.plan(ctx, job, video_id=row["video_id"])
        job = longvideo.load(ctx, job["id"])
        if err:
            job["status"] = "failed"
            longvideo.save(ctx, job)
            telegram.send(f"🎬 Automatic long video for \"{title}\" skipped: {err}")
            return 0
        if settings.auto_long_voice(ctx) == "me":
            job.update(voice="me", status="voicing")
            longvideo.save(ctx, job)
            telegram.send(f"🎬 \"{title}\" is done, so I wrote a 5-6 min 'best moments' video. Record it in your voice:")
            longvideo.prompt_part(ctx, job)
            return 1
        telegram.send(f"🎬 \"{title}\" is done: making a 5-6 min 'best moments' YouTube video with the AI voice…\n"
                      "(For YouTube money, your own voice is better: Settings → Auto long video voice.)",
                      [[("🛑 Stop this video", f"lx:{job['id']}")]])
        job["voice"] = "ai"
        longvideo.save(ctx, job)
        try:
            longvideo.ai_voice(ctx, job)
            longvideo.assemble(ctx, longvideo.load(ctx, job["id"]))
            longvideo.review(ctx, longvideo.load(ctx, job["id"]))
        except longvideo.Cancelled:
            telegram.send(f"🛑 Stopped the automatic video for \"{title}\". Nothing was uploaded.")
            return 0
        return 1
    return 0
