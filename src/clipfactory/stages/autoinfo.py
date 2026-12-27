"""Daily info post: once a day (after 5 pm by default) one carousel is made from the next topic idea and sent to
Telegram ready to post by hand (slides + caption + YouTube text + reel). Settings → Daily info post turns it off.
Topics rotate (cars, military base, cheats, characters, money tips…); things already posted are skipped, so the
cheat-codes topic continues with other cheats next time.
"""
from __future__ import annotations

import os
from datetime import datetime

from .. import db, infopost, settings
from ..context import Ctx
from ..services import telegram


def _now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(os.environ.get("CLIPFACTORY_TZ", "Asia/Kolkata")))
    except Exception:
        return datetime.now()


def run(ctx: Ctx, now: datetime | None = None) -> int:
    if not settings.info_daily_on(ctx) or not telegram.configured():
        return 0
    now = now or _now()
    if now.hour < settings.info_hour(ctx):
        return 0
    day = now.strftime("%Y%m%d")
    if db.kv_get(ctx.db, f"autoinfo_day:{day}"):
        return 0
    from ..v2.gemini import Gemini
    if not Gemini(ctx).available():
        return 0  # tried again on the next run (no Gemini quota now)
    db.kv_set(ctx.db, f"autoinfo_day:{day}", "1")
    k = int(db.kv_get(ctx.db, "autoinfo_next") or 0)
    for step in range(2):  # if one topic finds nothing confirmed, try the next one
        label, topic = infopost.IDEAS[(k + step) % len(infopost.IDEAS)]
        db.kv_set(ctx.db, "autoinfo_next", str(k + step + 1))
        job = infopost.new(ctx, topic)
        job["auto"] = True
        infopost.save(ctx, job)
        err = infopost.make(ctx, job)
        if err:
            job = infopost.load(ctx, job["id"])
            job["status"] = "failed"
            infopost.save(ctx, job)
            ctx.log.info("daily info post %r skipped: %s", topic, err)
            continue
        job = infopost.finish(ctx, infopost.load(ctx, job["id"]))
        infopost.deliver(ctx, job, intro="📸 Aaj ka info post ready hai. Post it when you like (6-9 pm gets the most "
                                         "saves).")
        return 1
    return 0
