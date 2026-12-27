"""housekeeping: keeps your disk clean (hourly). Only ever deletes inside data/.
Also: IG token refresh, R2 cleanup, nightly DB backup, weekly VACUUM."""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date
from pathlib import Path

from .. import db
from ..context import Ctx
from ..services import telegram
from ..services.instagram import IG
from ..services.storage import Storage
from ..util import is_inside, local_now, parse_iso, read_json, secrets_dir, utcnow


class Cleaner:
    def __init__(self, ctx: Ctx):
        self.ctx, self.base, self.freed = ctx, ctx.data, 0

    def rm(self, p: Path) -> None:
        p = Path(p)
        if not p.exists() or not is_inside(self.base, p):
            return
        try:
            size = p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            self.freed += size
        except OSError as e:
            self.ctx.log.warning("could not delete %s: %s", p, e)


def _age_h(p: Path) -> float:
    return (utcnow().timestamp() - p.stat().st_mtime) / 3600


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def clean(ctx: Ctx, emergency: bool = False) -> int:
    s = ctx.cfg.get("storage", {})
    c = Cleaner(ctx)
    factor = 0.5 if emergency else 1.0
    # 1. raw sources: delete source.mp4 once clips are rendered, or after source_max_hours regardless
    for row in ctx.db.execute("SELECT id, local_dir, status FROM sources WHERE local_dir IS NOT NULL").fetchall():
        d = Path(row["local_dir"])
        mp4 = d / "source.mp4"
        if not mp4.exists():
            continue
        pending = ctx.db.execute("SELECT COUNT(*) FROM clips WHERE source_id=? AND status='proposed'",
                                 (row["id"],)).fetchone()[0]
        done = row["status"] in ("mined", "failed", "rejected") and pending == 0
        if (done and s.get("delete_source_after_render", True)) or _age_h(mp4) > float(s.get("source_max_hours", 24)) * factor:
            c.rm(mp4)
    for d in (ctx.data / "sources").glob("*") if (ctx.data / "sources").exists() else []:
        for f in list(d.glob("*.wav")) + list(d.glob("*.part")) + list(d.glob("*.ytdl")) + list(d.glob("*.temp*")):
            if _age_h(f) > 2:
                c.rm(f)
    # 2. renders: posted -> delete after N hours; stale unposted; failed
    keep_post_h = float(s.get("render_keep_hours_after_post", 0))
    for r in ctx.db.execute("""SELECT r.id, r.path, r.status, r.variant, p.posted_at FROM renders r
                               LEFT JOIN posts p ON p.render_id=r.id WHERE r.path IS NOT NULL""").fetchall():
        p = Path(r["path"])
        if not p.exists():
            continue
        drop = False
        if r["status"] == "posted" and r["posted_at"]:
            drop = (utcnow() - parse_iso(r["posted_at"])).total_seconds() / 3600 >= keep_post_h
        elif r["status"] in ("qa_failed", "failed") and _age_h(p) > 24 * factor:
            drop = True
        elif r["status"] in ("rendered", "qa_passed", "awaiting_approval") and \
                _age_h(p) > 24 * float(s.get("unposted_render_max_days", 3)) * factor:
            drop = True
            ctx.db.execute("UPDATE renders SET status='failed', error='expired (stale trend)' WHERE id=?", (r["id"],))
        if drop:
            v = json.loads(r["variant"] or "{}")
            for f in [p, p.with_suffix(".ass"), Path(v.get("cover", "")), Path(v.get("thumb", ""))]:
                if str(f) not in ("", "."):
                    c.rm(f)
    # 2b. leftovers of crashed renders / scouting (temp cut files, proxies)
    for f in (ctx.data / "renders" / "tmp").glob("*") if (ctx.data / "renders" / "tmp").exists() else []:
        if f.is_file() and _age_h(f) > 3:
            c.rm(f)
    for f in (ctx.data / "sources").glob("*/v2_work/*.mp4") if (ctx.data / "sources").exists() else []:
        if _age_h(f) > 3:
            c.rm(f)
    # 3. previews, live leftovers, old reports
    for f in (ctx.data / "previews").glob("*") if (ctx.data / "previews").exists() else []:
        if _age_h(f) > 24 * float(s.get("preview_days", 7)):
            c.rm(f)
    for d in (ctx.data / "live").glob("*") if (ctx.data / "live").exists() else []:
        if d.is_dir() and not (d / "RECORDING").exists() and _age_h(d) > 0.2:
            c.rm(d)
    for f in (ctx.data / "outbox").glob("*.json") if (ctx.data / "outbox").exists() else []:
        if _age_h(f) > 24 * 7:
            c.rm(f)
    # 4. hard cap
    cap = float(s.get("max_gb", 15)) * 1e9
    if dir_size(ctx.data) > cap:
        files = sorted([f for f in (ctx.data / "renders").glob("*") if f.is_file()], key=lambda f: f.stat().st_mtime)
        for f in files:
            if dir_size(ctx.data) <= cap * 0.85:
                break
            c.rm(f)
    ctx.db.commit()
    gb = c.freed / 1e9
    if gb > 0:
        day = local_now(ctx.cfg).date().isoformat()
        prev = float(db.kv_get(ctx.db, f"freed_gb:{day}", "0"))
        db.kv_set(ctx.db, f"freed_gb:{day}", f"{prev + gb:.3f}")
        ctx.log.info("housekeeping freed %.2f GB", gb)
    return c.freed


def _r2_cleanup(ctx: Ctx) -> None:
    keep = float(ctx.cfg.get("storage", {}).get("r2_keep_days", 3))
    st = Storage(ctx)
    for row in ctx.db.execute("SELECT key, value FROM kv WHERE key LIKE 'r2:%'").fetchall():
        v = json.loads(row["value"])
        if (utcnow() - parse_iso(v["at"])).days >= keep:
            for k in v["keys"]:
                try:
                    st.delete(k)
                except Exception as e:
                    ctx.log.warning("R2 delete %s failed: %s", k, e)
                    break
            else:
                ctx.db.execute("DELETE FROM kv WHERE key=?", (row["key"],))
    ctx.db.commit()


def _tokens(ctx: Ctx) -> None:
    today = local_now(ctx.cfg).date().isoformat()
    for acc in ctx.cfg.get("accounts", []):
        if acc["platform"] != "instagram":
            continue
        saved = read_json(secrets_dir(ctx.cfg) / f"ig_{acc['id']}.json", {}) or {}
        host = ctx.cfg.get("instagram", {}).get("api_host", "https://graph.instagram.com")
        if saved.get("never_expires") or "graph.facebook.com" in host:
            continue  # Meta system-user token (IG_CONNECT): never expires, nothing to refresh
        k = f"ig_refreshed:{acc['id']}"
        last = db.kv_get(ctx.db, k)
        if last and (local_now(ctx.cfg).date() - date.fromisoformat(last)).days < 7:
            continue
        try:
            exp = IG(ctx, acc).refresh_token() if not ctx.dry_run else None
            db.kv_set(ctx.db, k, today)
            db.kv_set(ctx.db, "ig_token_warn", "")
            if exp:
                ctx.log.info("IG token %s refreshed, expires %s", acc["id"], exp)
        except Exception as e:
            msg = f"Instagram token refresh failed for {acc['id']}: {str(e)[:150]}"
            db.kv_set(ctx.db, "ig_token_warn", msg)
            telegram.alert(f"igtoken:{acc['id']}", msg + ". Run scripts/ig_token.py", 6 * 3600)


def _backup(ctx: Ctx) -> None:
    today = local_now(ctx.cfg).date().isoformat()
    if db.kv_get(ctx.db, "backup_day") == today or local_now(ctx.cfg).hour < 3:
        return
    bdir = ctx.data / "backups"
    bdir.mkdir(exist_ok=True)
    out = bdir / f"clipfactory-{today}.db"
    dst = sqlite3.connect(out)
    ctx.db.backup(dst)
    dst.close()
    for old in sorted(bdir.glob("clipfactory-*.db"))[:-7]:
        old.unlink()
    st = Storage(ctx)
    if st.configured() and not ctx.dry_run:
        try:
            st.s3.upload_file(str(out), st.bucket, f"backups/{out.name}")
        except Exception as e:
            ctx.log.warning("backup upload failed: %s", e)
    if local_now(ctx.cfg).weekday() == 0:
        ctx.db.execute("VACUUM")
    db.kv_set(ctx.db, "backup_day", today)


def _update_ytdlp(ctx: Ctx) -> None:
    """YouTube changes often break old yt-dlp versions: update weekly, then restart between runs."""
    import subprocess
    import sys

    from .. import netcheck
    if ctx.dry_run:
        return
    today = local_now(ctx.cfg).date()
    last = db.kv_get(ctx.db, "ytdlp_updated")
    if last and (today - date.fromisoformat(last)).days < 7:
        return
    if not netcheck.online():
        return
    db.kv_set(ctx.db, "ytdlp_updated", today.isoformat())
    # supply-chain safety: only releases at least 3 days old (a bad/malicious release is usually pulled by then),
    # pinned to an exact version, with automatic rollback if the new one doesn't import.
    want = {pkg: safe_version(pkg) for pkg in ("yt-dlp", "deno")}
    have = {pkg: installed_version(pkg) for pkg in want}
    todo = [p for p, v in want.items() if v and v != have.get(p)]
    if not todo:
        return
    spec = [("yt-dlp[default]" if p == "yt-dlp" else p) + f"=={want[p]}" for p in todo]
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", *spec], capture_output=True, text=True,
                       timeout=600)
    ok = r.returncode == 0 and subprocess.run([sys.executable, "-c", "import yt_dlp, yt_dlp_ejs"],
                                              capture_output=True, timeout=120).returncode == 0
    if ok:
        ctx.log.info("updated %s", ", ".join(spec))
        db.kv_set(ctx.db, "restart_requested", "1")
        return
    back = [("yt-dlp[default]" if p == "yt-dlp" else p) + f"=={have[p]}" for p in todo if have.get(p)]
    if back:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", *back], capture_output=True, timeout=600)
    ctx.log.warning("update %s failed, rolled back: %s", spec, (r.stderr or "")[-300:])
    telegram.alert("ytdlp", "Downloader update failed and was rolled back to the working version.", 24 * 3600)


def safe_version(pkg: str, min_age_days: float = 3.0) -> str | None:
    """Newest non-yanked release of `pkg` on PyPI that is at least `min_age_days` old."""
    import requests

    from ..util import parse_iso, utcnow
    try:
        rel = requests.get(f"https://pypi.org/pypi/{pkg}/json", timeout=20).json().get("releases") or {}
    except Exception:
        return None
    best = None
    for ver, files in rel.items():
        if not files or any(f.get("yanked") for f in files) or any(c.isalpha() for c in ver.replace(".", "")):
            continue  # skip pre-releases / dev builds
        t = min(parse_iso(f["upload_time_iso_8601"].replace(".000000", "")) for f in files)
        if (utcnow() - t).total_seconds() < min_age_days * 86400:
            continue
        key = tuple(int(x) for x in ver.split(".") if x.isdigit())
        if best is None or key > best[0]:
            best = (key, ver)
    return best[1] if best else None


def installed_version(pkg: str) -> str | None:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(pkg)
    except PackageNotFoundError:
        return None


def _security_reminder(ctx: Ctx) -> None:
    """Once a month: rotate the Instagram token and check 2-step logins (keys that never change get stolen)."""
    month = local_now(ctx.cfg).strftime("%Y-%m")
    if db.kv_get(ctx.db, "security_reminder") == month or local_now(ctx.cfg).day < 2:
        return
    db.kv_set(ctx.db, "security_reminder", month)
    telegram.send("🔐 Monthly security check (5 min):\n1. Make a fresh Instagram token: IG_CONNECT.bat on the laptop\n"
                  "2. cron-job.org: strong password + 2-step login on\n3. Telegram: Settings > Privacy > Two-Step "
                  "Verification on\n4. Facebook / Google: 2-step login on\n5. Windows: install updates, then "
                  "restart once", [[("✅ Done", "sec:done")]])


def run(ctx: Ctx) -> int:
    freed = clean(ctx)
    total, used, free = shutil.disk_usage(ctx.data)
    if free / 1e9 < float(ctx.cfg.get("storage", {}).get("min_free_gb", 20)):
        freed += clean(ctx, emergency=True)
        telegram.alert("disk", f"Low disk: {free / 1e9:.1f} GB free. Ran emergency cleanup.", 6 * 3600)
    for fn in (_r2_cleanup, _tokens, _backup, _update_ytdlp, _security_reminder):
        try:
            fn(ctx)
        except Exception as e:
            ctx.log.warning("housekeeping %s failed: %s", fn.__name__, e)
    return int(freed / 1e6)
