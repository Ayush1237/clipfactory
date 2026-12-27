"""doctor: one command that checks everything and says how to fix it.

  .venv\\Scripts\\python -m clipfactory.cli doctor          (or Telegram /health)
  .venv\\Scripts\\python -m clipfactory.cli doctor --fix    (also applies safe repairs)"""
from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from . import VERSION, db, netcheck
from .config import ROOT
from .util import iso, parse_iso, read_json, secrets_dir, utcnow

ICON = {"ok": "✅", "warn": "⚠️", "fail": "❌", "info": "ℹ️"}


def _c(level: str, name: str, detail: str = "", fix: str = "") -> dict:
    return {"level": level, "name": name, "detail": detail, "fix": fix}


def check_runtime() -> list[dict]:
    out = [_c("info", "version", f"{VERSION} (by Sky Developers) · Python {sys.version.split()[0]} · {sys.platform}")]
    if sys.version_info < (3, 10):
        out.append(_c("fail", "python", sys.version.split()[0], "Install Python 3.11+"))
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            out.append(_c("fail", tool, "not found", "Install ffmpeg and add it to PATH (GO.bat does this)"))
    if shutil.which("ffmpeg"):
        try:
            flt = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                                 timeout=20).stdout
            if " ass " not in flt:
                out.append(_c("fail", "ffmpeg captions", "ffmpeg has no 'ass' filter (libass)",
                              "Install a full ffmpeg build (gyan.dev 'full')"))
            else:
                out.append(_c("ok", "ffmpeg", "found, captions supported"))
            miss = [f for f in ("lut3d", "dblur", "blend", "colorlevels", "gblur", "rgbashift") if f" {f} " not in flt]
            if miss:
                out.append(_c("warn", "ffmpeg effects", "missing: " + ", ".join(miss) + " (those effects are skipped)",
                              "Install a recent full ffmpeg build (gyan.dev 'full')"))
        except Exception as e:
            out.append(_c("warn", "ffmpeg", str(e)[:100]))
    for mod, pip, need in (("faster_whisper", "faster-whisper", "captions"), ("google.genai", "google-genai", "AI"),
                           ("yt_dlp", "yt-dlp", "downloads"), ("cv2", "opencv-python-headless", "framing"),
                           ("chat_downloader", "chat-downloader", "chat hype"), ("numpy", "numpy", "core")):
        try:
            importlib.import_module(mod)
        except ImportError:
            out.append(_c("fail" if need in ("downloads", "core") else "warn", f"package {pip}", f"missing ({need})",
                          f"doctor --fix installs it (or: pip install {pip})"))
    try:
        from faster_whisper.utils import download_model
        from .config import load_config
        from .v2.defaults import DEFAULTS, merge
        cc = merge(DEFAULTS, load_config().get("v2") or {})["captions"]
        have = None
        for m in [cc.get("clip_model")] + list(cc.get("fallback_models") or []):
            try:
                download_model(m, local_files_only=True)
                have = m
                break
            except Exception:
                continue
        out.append(_c("ok", "caption model", f"{have} ready") if have == cc.get("clip_model") else
                   _c("warn" if have else "fail", "caption model",
                      f"only {have} downloaded" if have else "not downloaded (reels wait for captions)",
                      "doctor --fix downloads it (~1.6 GB, once)"))
    except ImportError:
        pass
    except Exception as e:
        out.append(_c("warn", "caption model", str(e)[:120]))
    try:
        import yt_dlp
        ver = yt_dlp.version.__version__
        y, m, d = (int(x) for x in ver.split(".")[:3])
        from datetime import date
        age = (date.today() - date(y, m, d)).days
        out.append(_c("ok" if age < 45 else "warn", "yt-dlp", f"{ver} ({age} days old)",
                      "" if age < 45 else "doctor --fix updates it (old versions break on YouTube changes)"))
    except Exception:
        pass
    try:  # since yt-dlp 2025.11 YouTube needs a JavaScript runtime + the EJS solver, else formats go missing / 403
        from importlib.util import find_spec
        from .stages.download import deno_path
        ejs = find_spec("yt_dlp_ejs") is not None
        dp = deno_path()
        if ejs and dp:
            out.append(_c("ok", "youtube js", f"Deno + EJS ready ({dp})"))
        else:
            out.append(_c("warn", "youtube js", ("no Deno" if not dp else "") + (" no EJS" if not ejs else ""),
                          "doctor --fix installs them (without them YouTube downloads lose 1080p or fail)"))
    except Exception:
        pass
    return out


def check_config(ctx) -> list[dict]:
    out = []
    cfgp = ROOT / "config" / "config.yaml"
    if not cfgp.exists():
        out.append(_c("fail", "config", "config/config.yaml missing (running on the EXAMPLE config)", "Run GO.bat"))
    if ctx.dry_run:
        out.append(_c("warn", "dry run", "DRY_RUN is on: NOTHING gets posted", "Set DRY_RUN=false in .env (GO step 7)"))
    accs = [a for a in ctx.cfg.get("accounts", []) if int(a.get("daily_target", 0) or 0) > 0]
    if not accs:
        out.append(_c("fail", "accounts", "no account with daily_target > 0", "Set daily_target in config.yaml"))
    for a in accs:
        if a.get("platform") == "instagram":
            sec = read_json(secrets_dir(ctx.cfg) / f"ig_{a['id']}.json", {}) or {}
            if not (sec.get("token") or a.get("token")):
                out.append(_c("fail", f"instagram {a['id']}", "not connected", "Run IG_CONNECT.bat"))
            if not a.get("slots"):
                out.append(_c("fail", f"instagram {a['id']}", "no posting slots", "Add slots: [\"09:00\", ...]"))
            if not a.get("profiles"):
                out.append(_c("warn", f"instagram {a['id']}", "no profiles -> gets no clips", "Add profiles: [gta6]"))
        if a.get("platform") == "youtube" and not (secrets_dir(ctx.cfg) / f"yt_{a['id']}.json").exists():
            out.append(_c("warn", f"youtube {a['id']}", "not connected (posting skipped)", "GO step 3"))
    if not ctx.profile_names():
        out.append(_c("warn", "profiles", "no active profiles", "Telegram: /profile on gta6"))
    for k, need in (("GEMINI_API_KEY", "AI picking (free key from aistudio.google.com)"),
                    ("TELEGRAM_BOT_TOKEN", "phone control"), ("TELEGRAM_OWNER_CHAT_ID", "phone control")):
        if not os.environ.get(k):
            out.append(_c("warn", k, f"missing: {need}", "GO.bat sets it"))
    if not os.environ.get("CRONJOB_API_KEY"):
        out.append(_c("warn", "cloud posting", "off: reels only go out while the laptop is on",
                      "Free cron-job.org key -> GO.bat step 8 (laptop-off posting)"))
    font = ctx.cfg.get("captions", {}).get("font", "Montserrat")
    fonts = [f.stem.lower() for f in (ROOT / "assets" / "fonts").glob("*.tt[fc]")]
    if not any(font.split()[0].lower() in f for f in fonts):
        out.append(_c("warn", "caption font", f"'{font}' not in assets/fonts (fallback font used)",
                      "Put the .ttf in assets/fonts"))
    if not out:
        out.append(_c("ok", "config", f"{len(accs)} active account(s), profiles {', '.join(ctx.profile_names())}"))
    return out


def check_state(ctx) -> list[dict]:
    out = []
    free = shutil.disk_usage(ctx.data).free / 1e9
    out.append(_c("fail" if free < 3 else "warn" if free < 10 else "ok", "disk", f"{free:.1f} GB free",
                  "" if free >= 10 else "Delete old files / lower storage.max_gb"))
    try:
        ok = ctx.db.execute("PRAGMA quick_check").fetchone()[0]
        out.append(_c("ok" if ok == "ok" else "fail", "database", ok, "" if ok == "ok" else "Restore data/backups/"))
    except Exception as e:
        out.append(_c("fail", "database", str(e)[:120]))
    hb = ctx.data / "heartbeat"
    t = parse_iso(hb.read_text(encoding="utf-8").strip()) if hb.exists() else None
    if not t:
        out.append(_c("warn", "daemon", "never ran", "Double-click run_night.bat"))
    else:
        age = (utcnow() - t).total_seconds() / 60
        out.append(_c("ok" if age < 90 else "warn", "daemon", f"last production tick {age:.0f} min ago",
                      "" if age < 90 else "Is the ClipFactory window open? Double-click run_night.bat"))
    running = daemon_running(ctx.data)
    if running is False:
        out.append(_c("fail", "running", "ClipFactory is NOT running now (the bot can't answer)",
                      "Double-click run_night.bat (with auto-start on, Task Scheduler restarts it within 10 min). "
                      "Remote: powershell Start-ScheduledTask -TaskName ClipFactory"))
    pulse = ctx.data / "bot_pulse"
    if running is not False and pulse.exists() and os.environ.get("TELEGRAM_BOT_TOKEN"):
        try:
            p_age = (utcnow() - parse_iso(pulse.read_text(encoding="utf-8").strip())).total_seconds()
            if p_age > 300:
                out.append(_c("warn", "telegram bot", f"not reading messages for {p_age / 60:.0f} min",
                              "Restart: close the ClipFactory window and double-click run_night.bat"))
        except Exception:
            pass
    if db.kv_get(ctx.db, "publishing_paused") == "1":
        out.append(_c("warn", "publishing", "PAUSED", "Telegram: /resume"))
    off = db.kv_get(ctx.db, "offline_since")
    if off:
        out.append(_c("warn", "internet", f"offline since {off}", "Check Wi-Fi; posting resumes automatically"))
    q = lambda sql, *a: ctx.db.execute(sql, a).fetchone()[0]  # noqa: E731
    day = (utcnow() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    waiting = q("SELECT COUNT(*) FROM renders WHERE status='awaiting_approval'")
    ready = q("SELECT COUNT(*) FROM renders WHERE status IN ('qa_passed','scheduled')")
    failed_posts = q("SELECT COUNT(*) FROM posts WHERE status='failed'")
    failed_r = q("SELECT COUNT(*) FROM renders WHERE status='failed' AND created_at>=?", day)
    posted = q("SELECT COUNT(*) FROM posts WHERE status='posted' AND posted_at>=?", iso(utcnow() - timedelta(hours=24)))
    out.append(_c("info", "pipeline", f"ready {ready} · waiting approval {waiting} · posted 24h {posted}"))
    if waiting:
        out.append(_c("warn", "approval", f"{waiting} reels wait for your OK", "Telegram: /pending or /approveall"))
    if failed_posts:
        out.append(_c("warn", "failed posts", str(failed_posts), "Telegram: /retry"))
    if failed_r:
        out.append(_c("warn", "failed renders (24h)", str(failed_r), "Self-heal retries them; /errors shows why"))
    ex = [r[0].split(":", 1)[1] for r in ctx.db.execute("SELECT key FROM kv WHERE key LIKE 'gemini_exhausted:%' "
                                                         "AND value=?", (_pt(),)).fetchall()]
    if ex:
        out.append(_c("info", "free Gemini", f"used up today: {', '.join(ex)} (resets ~1:30 pm IST)"))
    return out


def _pt() -> str:
    from .v2.gemini import _pt_day
    return _pt_day()


def check_online(ctx) -> list[dict]:
    out = []
    if not netcheck.online(cache_s=0):
        return [_c("fail", "internet", "no connection", "Connect Wi-Fi; everything resumes automatically")]
    out.append(_c("ok", "internet", "online"))
    from .services import telegram
    if telegram.configured():
        me = telegram.call("getMe", http_timeout=15)
        out.append(_c("ok", "telegram", "bot OK") if me and me.get("ok") else
                   _c("fail", "telegram", str(me)[:120], "Check TELEGRAM_BOT_TOKEN (GO step 5)"))
    for a in ctx.cfg.get("accounts", []):
        if a.get("platform") != "instagram" or int(a.get("daily_target", 0) or 0) <= 0:
            continue
        sec = read_json(secrets_dir(ctx.cfg) / f"ig_{a['id']}.json", {}) or {}
        if not (sec.get("token") or a.get("token")):
            continue  # already reported as "not connected"
        try:
            from .services.instagram import IG
            used, total = IG(ctx, a).publishing_limit()
            out.append(_c("ok", f"instagram {a['id']}", f"connected, {used}/{total} posts used in 24h"))
        except Exception as e:
            out.append(_c("fail", f"instagram {a['id']}", str(e)[:160], "Run IG_CONNECT.bat again"))
    if os.environ.get("CRONJOB_API_KEY"):
        try:
            from .services.cronjob import CronJobs
            jobs = CronJobs(os.environ["CRONJOB_API_KEY"])._call("GET", "/jobs").get("jobs", [])
            staged = ctx.db.execute("SELECT COUNT(*) FROM posts WHERE status='staged'").fetchone()[0]
            out.append(_c("ok", "cloud posting", f"ready · {staged} reels uploaded ahead · {len(jobs)} timers"))
        except Exception as e:
            out.append(_c("fail", "cloud posting", str(e)[:160], "Check CRONJOB_API_KEY (GO.bat step 8)"))
    if os.environ.get("GEMINI_API_KEY"):
        try:
            from .v2.gemini import Gemini
            g = Gemini(ctx)
            r = g.text_json('Reply with JSON {"ok": true}', service="gemini_text")
            out.append(_c("ok", "gemini", "free key works") if isinstance(r, dict) else
                       _c("warn", "gemini", (g.last_error or "no answer")[:160],
                          "New free key at aistudio.google.com/apikey (no card)"))
        except Exception as e:
            out.append(_c("warn", "gemini", str(e)[:160]))
    return out


def apply_fixes(ctx, report: list[dict]) -> list[dict]:
    done = []
    missing = [c["name"].split(" ", 1)[1] for c in report if c["name"].startswith("package ")]
    old_ytdlp = any(c["name"] == "yt-dlp" and c["level"] == "warn" for c in report)
    pk = missing + (["yt-dlp"] if old_ytdlp and "yt-dlp" not in missing else [])
    if any(c["name"] == "youtube js" and c["level"] != "ok" for c in report):
        pk = [p for p in pk if p != "yt-dlp"] + ["yt-dlp[default]", "deno"]
    if pk:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", *pk], capture_output=True, text=True,
                           timeout=900)
        done.append(_c("ok" if r.returncode == 0 else "fail", "fix: packages", " ".join(pk),
                       "" if r.returncode == 0 else (r.stderr or "")[-200:]))
    if any(c["name"] == "caption model" and c["level"] in ("warn", "fail") for c in report) and netcheck.online():
        try:
            from faster_whisper.utils import download_model
            from .v2 import cfg as v2cfg
            m = v2cfg(ctx)["captions"].get("clip_model", "large-v3-turbo")
            download_model(m)
            done.append(_c("ok", "fix: caption model", f"{m} downloaded"))
        except Exception as e:
            done.append(_c("fail", "fix: caption model", str(e)[:160], "Check internet / disk space"))
    from .stages import selfheal
    n = selfheal.requeue_failed_posts(ctx) if netcheck.online() else 0
    rr, dl = selfheal.heal_renders(ctx)
    done.append(_c("ok", "fix: self-heal", f"{n} posts requeued, {rr} renders retrying, {dl} sources re-downloading"))
    try:
        from .v2 import sfx
        sfx.ensure(ROOT / "assets" / "sfx")
        done.append(_c("ok", "fix: sound effects", "assets/sfx ready"))
    except Exception as e:
        done.append(_c("warn", "fix: sound effects", str(e)[:100]))
    return done



def daemon_running(data: Path) -> bool | None:
    """True/False if we can tell whether the ClipFactory daemon is alive, None if unknown.
    (Never uses os.kill(pid, 0): on Windows that would KILL the process.)"""
    pid_file = data / "daemon.pid"
    try:
        if pid_file.exists() and int(pid_file.read_text(encoding="utf-8").strip() or 0) == os.getpid():
            return True  # we are the daemon (/health from Telegram)
    except ValueError:
        pass
    if sys.platform != "win32":
        return None  # fcntl locks are per process: can't test from here reliably
    from filelock import FileLock, Timeout
    lock = FileLock(str(data / "daemon.lock"))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        return True
    except Exception:
        return None
    lock.release()
    return False

def run(ctx, fix: bool = False, online: bool = True) -> list[dict]:
    rep: list[dict] = []
    for fn in (check_runtime, lambda: check_config(ctx), lambda: check_state(ctx)):
        try:
            rep += fn()
        except Exception as e:
            rep.append(_c("warn", "check crashed", str(e)[:160]))
    if online:
        try:
            rep += check_online(ctx)
        except Exception as e:
            rep.append(_c("warn", "online checks", str(e)[:160]))
    if fix:
        rep += apply_fixes(ctx, rep)
    return rep


def render(rep: list[dict], plain: bool = False) -> str:
    bad = sum(c["level"] == "fail" for c in rep)
    warn = sum(c["level"] == "warn" for c in rep)
    head = "🩺 ClipFactory health: " + ("ALL GOOD" if not bad and not warn else f"{bad} problems, {warn} warnings")
    lines = [head]
    order = {"fail": 0, "warn": 1, "ok": 2, "info": 3}
    for c in sorted(rep, key=lambda c: order[c["level"]]):
        ln = f"{ICON[c['level']]} {c['name']}: {c['detail']}"
        if c["fix"] and c["level"] in ("fail", "warn"):
            ln += f"\n    → {c['fix']}"
        lines.append(ln)
    return "\n".join(lines)


if __name__ == "__main__":
    from .cli import make_ctx
    _ctx = make_ctx()
    _rep = run(_ctx, fix="--fix" in sys.argv, online="--offline" not in sys.argv)
    print(render(_rep))
    sys.exit(1 if any(c["level"] == "fail" for c in _rep) else 0)


__all__ = ["run", "render", "Path"]
