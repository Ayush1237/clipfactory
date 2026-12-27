"""CLI: clipfactory init-db | run | add-url | live | status | daemon | try-render | report | approve"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Optional

os.environ.setdefault("PYTHONUTF8", "1")          # child processes (ffmpeg wrappers, pip) speak UTF-8 too
for _stream in (sys.stdout, sys.stderr):          # Windows consoles default to cp1252 -> emoji/Hindi crashed
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import typer
from rich.console import Console
from rich.table import Table

from . import db
from .config import load_config
from .context import Ctx
from .log import get_logger
from .models import MANUAL_PRIORITY, RIGHTS_BASIS
from .pipeline import PRODUCTION, STAGES, run_stages

app = typer.Typer(add_completion=False, help="ClipFactory production system")
console = Console()

_YT_ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})")


def make_ctx(profile: Optional[str] = None, dry_run: Optional[bool] = None) -> Ctx:
    cfg = load_config()
    data = Path(cfg["paths"]["data"])
    con = db.connect(data)
    db.init(con)
    if dry_run is None:  # "Go live" / "Test mode" from Telegram settings wins over .env
        from . import settings
        dry_run = settings.dry_run_override(con)
    return Ctx(cfg=cfg, db=con, log=get_logger(data),
               dry_run=cfg["dry_run"] if dry_run is None else dry_run,
               data=data, only_profile=profile)


def run_group(group: str, profile: Optional[str] = None) -> None:
    names = {"production": PRODUCTION, "publish": ["publish", "prestage"], "live": ["live"], "analytics": ["analytics"],
             "housekeeping": ["selfheal", "housekeeping"], "report": ["report"], "branding": ["branding"],
             "selfheal": ["selfheal"]}[group]
    ctx = make_ctx(profile)
    try:
        for _ in range(3):  # a video sent from Telegram during a long run gets picked up right after it
            if group == "production":
                db.kv_set(ctx.db, "kick:production", "")
            run_stages(ctx, names, group=group)
            if group != "production" or db.kv_get(ctx.db, "kick:production") != "1":
                break
    finally:
        ctx.db.close()


@app.command("init-db")
def init_db() -> None:
    ctx = make_ctx()
    console.print(f"DB ready at {ctx.data / 'clipfactory.db'}  (dry_run={ctx.dry_run})")


@app.command()
def run(stage: Optional[list[str]] = typer.Option(None, "--stage", "-s", help="Run only these stages"),
        profile: Optional[str] = typer.Option(None, "--profile", "-p"),
        dry_run: Optional[bool] = typer.Option(None, "--dry-run/--live")) -> None:
    """Run one production tick + publish (or selected stages)."""
    names = stage or PRODUCTION + ["publish"]
    bad = [n for n in names if n not in STAGES]
    if bad:
        raise typer.BadParameter(f"unknown stage(s): {bad}. Known: {list(STAGES)}")
    ctx = make_ctx(profile, dry_run)
    res = run_stages(ctx, names)
    t = Table("stage", "status", "processed")
    for k, (s, n) in res.items():
        t.add_row(k, s, str(n))
    console.print(t)


@app.command("add-url")
def add_url(url: str,
            profile: str = typer.Option(..., "--profile", "-p"),
            rights: str = typer.Option(..., "--rights", "-r", help="own|permission|clipping_campaign|cc_by"),
            note: str = typer.Option("", "--note")) -> None:
    """Queue a specific video (YouTube URL or local file) with top priority."""
    if rights not in RIGHTS_BASIS:
        raise typer.BadParameter(f"--rights must be one of {sorted(RIGHTS_BASIS)}")
    ctx = make_ctx()
    if profile not in ctx.cfg["profiles"]:
        raise typer.BadParameter(f"unknown profile {profile}")
    m = _YT_ID.search(url)
    if m:
        vid, platform, url = m.group(1), "youtube", f"https://www.youtube.com/watch?v={m.group(1)}"
    elif url.startswith("file://") or Path(url).exists():
        p = Path(url.removeprefix("file://")).resolve()
        vid, platform, url = f"local_{p.stem}", "local", f"file://{p}"
    else:
        raise typer.BadParameter("unsupported URL (YouTube link or local video file)")
    ctx.db.execute(
        "INSERT INTO sources(platform,video_id,url,profile,rights_basis,rights_note,priority,status,channel_name) "
        "VALUES(?,?,?,?,?,?,?,'approved',?) ON CONFLICT(video_id) DO UPDATE SET priority=excluded.priority",
        (platform, vid, url, profile, rights, note, MANUAL_PRIORITY, "local" if platform == "local" else None))
    ctx.db.commit()
    console.print(f"queued {vid} for {profile} (priority {MANUAL_PRIORITY})")


@app.command()
def live(url: str, profile: str = typer.Option(..., "--profile", "-p"),
         rights: str = typer.Option(..., "--rights", "-r")) -> None:
    """Queue a live stream to be clipped while live (the daemon must be running)."""
    if rights not in RIGHTS_BASIS:
        raise typer.BadParameter(f"--rights must be one of {sorted(RIGHTS_BASIS)}")
    from .stages.live import queue_live
    queue_live(make_ctx(), url, profile, rights)
    console.print("queued; the daemon checks every 2 minutes")


@app.command()
def status() -> None:
    from .bot import status_text
    console.print(status_text(make_ctx()))


@app.command()
def report() -> None:
    """Print the morning report now (also sends it to Telegram if configured)."""
    from .stages.report import build
    console.print(build(make_ctx()))


@app.command()
def approve(render_id: int, reject: bool = typer.Option(False, "--reject")) -> None:
    ctx = make_ctx()
    ctx.db.execute("UPDATE renders SET status=? WHERE id=? AND status='awaiting_approval'",
                   ("failed" if reject else "qa_passed", render_id))
    ctx.db.commit()
    console.print("done")


@app.command("try-render")
def try_render(video: Path, start: float = typer.Option(0.0), end: float = typer.Option(30.0),
               account: Optional[str] = typer.Option(None, help="account id for colours/style"),
               hook: str = typer.Option("GTA 6 ka yeh detail dekha?"),
               layout: Optional[str] = typer.Option(None, help="blur_fill|center_crop|facecam_split|stack_letterbox"),
               style: str = typer.Option("clean", help="edit style: clean | reaction_pro | any in config edit_styles"),
               transcribe: bool = typer.Option(True, help="run whisper for captions")) -> None:
    """Tuning helper: render one clip from any local video with your current settings -> data/previews/."""
    from .render import captions, covers
    from .render.engine import RenderJob, render
    from .render.layouts import facecam_box
    from .services import ffmpeg
    from .config import ROOT
    ctx = make_ctx()
    acc = next((a for a in ctx.cfg["accounts"] if a["id"] == account), ctx.cfg["accounts"][0])
    out_dir = ctx.data / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    words = []
    if transcribe:
        from .stages.transcribe import transcribe_file, whisper_available
        if whisper_available():
            wav = ffmpeg.extract_audio(video, out_dir / "try.wav", start=start, dur=end - start)
            t = transcribe_file(ctx, wav, None, offset=start)
            words = captions.words_for_clip(t, start, end, {}, acc.get("caption_lang", "hinglish"), t["language"])
            wav.unlink(missing_ok=True)
        else:
            console.print("[yellow]faster-whisper not installed: no captions[/]")
    from .stages.render import EDIT_STYLES, reaction_peaks
    est = {**EDIT_STYLES.get(style, {}), **(ctx.cfg.get("edit_styles", {}).get(style) or {})}
    cc = ctx.cfg.get("captions", {})
    reveal = est.get("captions") == "reveal"
    dur = end - start
    ass = out_dir / "try.ass"
    ass.write_text(captions.build_ass(
        words, dur, hook=hook if est.get("hook", True) else None, credit="Credit: Creator", cta=acc.get("cta"),
        font=cc.get("font", "Montserrat"), size=int(est.get("caption_size", cc.get("size", 80))),
        highlight=acc.get("highlight_color", "&H0000E5FF"), y=int(est.get("caption_y", cc.get("y", 1250))),
        mode="reveal" if reveal else "highlight", max_words=int(est.get("max_words", 3)), glow=bool(est.get("glow")),
        emphasis=captions.pick_emphasis(words, None, []) if reveal else None, palette=est.get("palette"),
        outro=hook if est.get("outro") else None,
        headline=hook if est.get("headline") else None, headline_y=int(est.get("headline_y", 140))), encoding="utf-8")
    lay = layout or est.get("layout")
    fb = facecam_box(video, start, end) if lay in (None, "facecam_split", "stack_letterbox") else None
    lay = lay or ("facecam_split" if fb else "blur_fill")
    punches = reaction_peaks(video, start, dur, int(est.get("punch_zooms", 0)))
    out = render(RenderJob(src=video, start=start, dur=dur, out=out_dir / f"try_{acc['id']}_{style}.mp4",
                           layout=lay, facebox=fb, ass=ass, fontsdir=ROOT / "assets" / "fonts", punches=punches,
                           flashes=punches[:1] if est.get("flash") else [], grade=bool(est.get("grade")),
                           outro_dim=(dur - 1.8) if est.get("outro") else None))
    t = covers.best_frame_time(video, start, end)
    cv, th = covers.make_covers(video, t, hook, out_dir, f"try_{acc['id']}")
    console.print(f"layout={lay}\nvideo: {out}\ncover: {cv}\nthumb: {th}")


@app.command()
def daemon() -> None:
    """Run forever: production, publishing, live, analytics, report, housekeeping, branding + Telegram bot."""
    from apscheduler.executors.pool import ThreadPoolExecutor
    from apscheduler.schedulers.blocking import BlockingScheduler

    from filelock import FileLock, Timeout

    from . import VERSION
    from .bot import Bot

    cfg = load_config()
    data = Path(cfg["paths"]["data"])
    data.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(data / "daemon.lock"))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        console.print("[yellow]ClipFactory is already running in another window. This one will close.[/]")
        raise SystemExit(3)
    (data / "daemon.pid").write_text(str(os.getpid()), encoding="utf-8")
    _no_quickedit()
    sch = cfg.get("schedule", {})
    s = BlockingScheduler(timezone=cfg["timezone"],
                          executors={"prod": ThreadPoolExecutor(1), "pub": ThreadPoolExecutor(1),
                                     "live": ThreadPoolExecutor(1), "misc": ThreadPoolExecutor(1),
                                     "beat": ThreadPoolExecutor(1)},
                          job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600})
    from zoneinfo import ZoneInfo
    now = dt.datetime.now(ZoneInfo(cfg["timezone"]))  # aware: naive times misfired when PC clock != IST
    s.add_job(run_group, "interval", args=["production"], minutes=sch.get("production_every_min", 30),
              executor="prod", id="production", next_run_time=now)
    s.add_job(run_group, "interval", args=["publish"], minutes=sch.get("publish_every_min", 3),
              executor="pub", id="publish", next_run_time=now + dt.timedelta(seconds=20))
    if cfg.get("live", {}).get("enabled"):
        s.add_job(run_group, "interval", args=["live"], minutes=2, executor="live", id="live",
                  next_run_time=now + dt.timedelta(seconds=40))
    s.add_job(run_group, "interval", args=["housekeeping"], hours=1, executor="misc", id="housekeeping",
              next_run_time=now + dt.timedelta(minutes=2))
    s.add_job(run_group, "cron", args=["analytics"], hour="2,8,14,20", minute=15, executor="misc", id="analytics")
    s.add_job(run_group, "cron", args=["report"], hour=8, minute=0, executor="misc", id="report")
    s.add_job(run_group, "cron", args=["branding"], day_of_week="sun", hour=10, minute=0, executor="misc",
              id="branding")
    s.add_job(run_group, "date", args=["selfheal"], executor="misc", id="selfheal_boot",
              run_date=now + dt.timedelta(seconds=60))
    s.add_job(_restart_if_requested, "interval", minutes=5, executor="misc", id="restart_check")
    if os.environ.get("HEALTHCHECK_URL", "").startswith("http"):
        s.add_job(_heartbeat, "interval", minutes=10, executor="beat", id="heartbeat",
                  next_run_time=now + dt.timedelta(seconds=30))
    def kick(group: str) -> None:
        """Telegram asked for something now: run that job immediately (or right after the current run)."""
        if group == "production":
            c = make_ctx()
            try:
                db.kv_set(c.db, "kick:production", "1")
            finally:
                c.db.close()
        job = s.get_job(group)
        if job:
            job.modify(next_run_time=dt.datetime.now(now.tzinfo))
        else:
            threading.Thread(target=run_group, args=(group,), daemon=True).start()

    threading.Thread(target=Bot(make_ctx, run_group, kick=kick).loop, daemon=True, name="telegram-bot").start()
    c0 = make_ctx()
    dry = c0.dry_run
    c0.db.close()
    console.print(f"clipfactory {VERSION} daemon started (dry_run={dry}). Ctrl+C to stop.")
    try:
        from .services import telegram
        telegram.send(f"🟢 ClipFactory {VERSION} started{' (TEST MODE - nothing will post)' if dry else ''}. "
                      "Paste a YouTube link to make reels, or tap 🏠 Menu.",
                      keyboard=telegram.reply_kb([["📥 Add video", "📊 Status"], ["📅 Queue", "✅ Approvals"],
                                                  ["⚙️ Settings", "🏠 Menu"]], "Paste a YouTube link…"))
        from .selfupdate import report_last
        msg = report_last(data)
        if msg:
            telegram.send(msg)
    except Exception:
        pass
    try:
        s.start()
    except (KeyboardInterrupt, SystemExit):
        from .stages.live import _RECORDERS
        for r in _RECORDERS.values():
            r.stop()


def _no_quickedit() -> None:
    """Windows: clicking inside a console window ("Select" mode) freezes the program writing to it until Esc is
    pressed. The daemon logs to its window from every thread, so one stray click froze all of ClipFactory."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)  # QuickEdit off, extended flags on
    except Exception:
        pass


def _heartbeat() -> None:
    """Dead-man switch: ping healthchecks.io (free). If the laptop sleeps, crashes or loses power, the pings stop
    and healthchecks.io messages your phone (its Telegram integration) even though ClipFactory can't."""
    import requests
    try:
        requests.get(os.environ["HEALTHCHECK_URL"], timeout=10)
    except Exception:
        pass


def _restart_if_requested() -> None:
    """After a self-update (e.g. new yt-dlp) restart cleanly between production runs; run_night.bat brings us back."""
    from filelock import FileLock, Timeout
    ctx = make_ctx()
    try:
        if db.kv_get(ctx.db, "restart_requested") != "1":
            return
        lk = FileLock(str(ctx.data / "locks" / "production.lock"))
        try:
            lk.acquire(timeout=0)
        except Timeout:
            return
        db.kv_set(ctx.db, "restart_requested", "")
        lk.release()
    finally:
        ctx.db.close()
    console.print("restarting to load updates...")
    os._exit(0)


@app.command()
def doctor(fix: bool = typer.Option(False, "--fix", help="apply safe repairs"),
           online: bool = typer.Option(True, "--online/--offline", help="also test Gemini / Instagram / Telegram")) -> None:
    """Check everything (keys, accounts, ffmpeg, fonts, disk, stuck items) and print how to fix problems."""
    from . import doctor as doc
    ctx = make_ctx()
    try:
        rep = doc.run(ctx, fix=fix, online=online)
        print(doc.render(rep), flush=True)
        raise typer.Exit(1 if any(c["level"] == "fail" for c in rep) else 0)
    finally:
        ctx.db.close()


__all__ = ["app", "make_ctx", "run_group", "json"]

if __name__ == "__main__":
    app()
