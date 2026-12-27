"""Stage registry + runner. Stages: run(ctx) -> int. Groups are file-locked so runs never overlap."""
from __future__ import annotations

from typing import Callable

from filelock import FileLock, Timeout

from . import db
from .context import Ctx
from .stages import (analytics, autoinfo, autolong, branding, channels, discover, download, housekeeping, live, longscan, mine, prestage, publish,
                     qa, render, report, review, rights, schedule, selfheal, transcribe)

STAGES: dict[str, Callable[[Ctx], int]] = {
    "discover": discover.run,
    "rights": rights.run,
    "download": download.run,
    "transcribe": transcribe.run,
    "mine": mine.run,
    "render": render.run,
    "qa": qa.run,
    "review": review.run,
    "schedule": schedule.run,
    "publish": publish.run,
    "analytics": analytics.run,
    "report": report.run,
    "housekeeping": housekeeping.run,
    "live": live.run,
    "branding": branding.run,
    "longscan": longscan.run,
    "channels": channels.run,
    "autolong": autolong.run,
    "autoinfo": autoinfo.run,
    "selfheal": selfheal.run,
    "prestage": prestage.run,
}

PRODUCTION = ["discover", "channels", "rights", "longscan", "download", "transcribe", "mine", "render", "qa", "review", "schedule",
              "autolong", "autoinfo"]


def run_stages(ctx: Ctx, names: list[str], group: str | None = None) -> dict[str, tuple[str, int]]:
    lock_dir = ctx.data / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_dir / f"{group or 'manual'}.lock"))
    try:
        lock.acquire(timeout=0 if group else 600)
    except Timeout:
        ctx.log.info("group %s already running, skipping", group)
        return {}
    try:
        return _run(ctx, names)
    finally:
        lock.release()


def _run(ctx: Ctx, names: list[str]) -> dict[str, tuple[str, int]]:
    results: dict[str, tuple[str, int]] = {}
    for name in names:
        fn = STAGES[name]
        cur = ctx.db.execute("INSERT INTO runs(stage,started_at,status) VALUES(?,?,?)",
                             (name, db.now_iso(), "running"))
        ctx.db.commit()
        rid = cur.lastrowid
        try:
            n, status, err = int(fn(ctx) or 0), "ok", None
        except NotImplementedError as e:
            n, status, err = 0, "not_built", str(e)
        except Exception as e:  # one stage failing must not stop the others
            n, status, err = 0, "error", repr(e)[:1000]
            ctx.log.exception("stage %s failed", name)
        ctx.db.execute("UPDATE runs SET finished_at=?, status=?, processed=?, error=? WHERE id=?",
                       (db.now_iso(), status, n, err, rid))
        ctx.db.commit()
        results[name] = (status, n)
        if n:
            ctx.log.info("stage %-12s %s (%d)", name, status, n)
    ctx.db.execute("DELETE FROM runs WHERE started_at < datetime('now','-14 days')")
    ctx.db.commit()
    (ctx.data / "heartbeat").write_text(db.now_iso(), encoding="utf-8")
    return results

# ClipFactory v2 (scout + FX editor + synced captions)
from .v2 import hooks as _v2  # noqa: E402
_v2.install(STAGES, PRODUCTION)
