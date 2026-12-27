"""download: approved -> downloaded. YouTube via yt-dlp, or a local file (file:// or data/inbox)."""
from __future__ import annotations

import shutil
from pathlib import Path

from .. import db
from ..context import Ctx
from ..services import ffmpeg
from ..util import iso, parse_iso, write_json

FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"


BOT_CHECK = ("sign in to confirm", "not a bot", "use --cookies", "cookies-from-browser", "http error 403",
             "login required")


def deno_path() -> str | None:
    """YouTube needs a real JavaScript runtime since yt-dlp 2025.11 (else 1080p formats go missing or 403).
    The `deno` pip package puts deno(.exe) next to python in the venv, which is not on PATH for run_night.bat."""
    import shutil
    import sys
    for c in (Path(sys.executable).parent / "deno.exe", Path(sys.executable).parent / "deno",
              Path(sys.executable).parent / "Scripts" / "deno.exe"):
        if c.exists():
            return str(c)
    return shutil.which("deno")


def _ytdlp(ctx: Ctx, url: str, out_dir: Path) -> dict:
    import yt_dlp
    opts = {"format": FORMAT, "merge_output_format": "mp4", "outtmpl": str(out_dir / "source.%(ext)s"),
            "writeinfojson": True, "quiet": True, "no_warnings": True, "noplaylist": True, "retries": 3,
            "fragment_retries": 3, "concurrent_fragment_downloads": 4}
    dp = deno_path()
    if dp:
        opts["js_runtimes"] = {"deno": {"path": dp}}
    dcfg = ctx.cfg.get("download", {})
    cookie = dcfg.get("cookiefile")
    if cookie:
        opts["cookiefile"] = cookie
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:
        # YouTube "confirm you're not a bot": retry with the cookies of a browser where you are logged in
        want = dcfg.get("cookies_from_browser", "auto")
        if cookie or want in (None, "", "none", False) or not any(k in str(e).lower() for k in BOT_CHECK):
            raise
        browsers = ["firefox", "edge", "chrome", "brave"] if want == "auto" else [str(want)]
        last = e
        for b in browsers:
            try:
                with yt_dlp.YoutubeDL({**opts, "cookiesfrombrowser": (b,)}) as ydl:
                    info = ydl.extract_info(url, download=True)
                ctx.log.info("download %s worked with %s cookies", url, b)
                break
            except Exception as e2:  # browser not installed / cookie DB locked / still blocked
                last = e2
        else:
            raise last
    mp4 = out_dir / "source.mp4"
    if not mp4.exists():
        cands = sorted(out_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
        cands = [c for c in cands if c.suffix in (".mp4", ".mkv", ".webm")]
        if not cands:
            raise RuntimeError("download produced no video file")
        if cands[0].suffix != ".mp4":
            ffmpeg.run(["-i", cands[0], "-c", "copy", mp4])
            cands[0].unlink()
        else:
            cands[0].rename(mp4)
    keep = {k: info.get(k) for k in ("id", "title", "channel", "channel_id", "uploader", "upload_date", "duration",
                                     "view_count", "heatmap", "chapters", "webpage_url", "language")}
    try:
        h = int((ffmpeg.video_stream(ffmpeg.probe(mp4)) or {}).get("height") or 0)
        keep["height"] = h
        if 0 < h < 720:
            ctx.log.warning("download %s is only %dp (YouTube JS runtime missing?) - reels will look soft", url, h)
            from .. import db as _db
            if not _db.kv_get(ctx.db, "lowres_note"):
                _db.kv_set(ctx.db, "lowres_note", "1")
                from ..services import telegram
                telegram.send(f"⚠️ A video downloaded at only {h}p, so reels will look soft. Run DOCTOR.bat on the "
                              "laptop: it repairs the YouTube downloader (Deno).")
    except Exception:
        pass
    write_json(out_dir / "info.json", keep)
    for f in out_dir.glob("source.info.json"):
        f.unlink()
    return keep


def _local(src: str, out_dir: Path) -> dict:
    p = Path(src.removeprefix("file://"))
    shutil.copy2(p, out_dir / "source.mp4")
    d = ffmpeg.duration(out_dir / "source.mp4")
    info = {"id": p.stem, "title": p.stem, "channel": "local", "duration": d, "heatmap": None, "chapters": None}
    write_json(out_dir / "info.json", info)
    return info


def run(ctx: Ctx) -> int:
    limit = int(ctx.cfg.get("download", {}).get("max_per_run", 2))
    rows = ctx.db.execute("SELECT * FROM sources WHERE status='approved' ORDER BY priority DESC, score DESC "
                          "LIMIT ?", (limit,)).fetchall()
    n = 0
    long_on = ctx.cfg.get("long_video", {}).get("enabled", True)
    for row in rows:
        if long_on and row["platform"] == "youtube" and not db.kv_get(ctx.db, f"longscan_short:{row['id']}") \
                and not db.kv_get(ctx.db, f"redownload_only:{row['id']}") \
                and not (row["duration_s"] and float(row["duration_s"]) < 1800):
            continue  # length not checked yet: a 24 h video must never be downloaded whole (longscan decides)
        out_dir = ctx.data / "sources" / row["video_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            info = _local(row["url"], out_dir) if row["platform"] == "local" else _ytdlp(ctx, row["url"], out_dir)
            pub = parse_iso(info.get("upload_date")) if info.get("upload_date") else None
            again = db.kv_get(ctx.db, f"redownload_only:{row['id']}") == "1"  # self-heal: clips exist already
            ctx.db.execute(
                f"UPDATE sources SET status='{'mined' if again else 'downloaded'}', local_dir=?, title=COALESCE(title,?), "
                "channel_name=COALESCE(channel_name,?), channel_id=COALESCE(channel_id,?), "
                "published_at=COALESCE(published_at,?), duration_s=?, views=COALESCE(?,views), error=NULL, "
                "updated_at=datetime('now') WHERE id=?",
                (str(out_dir), info.get("title"), info.get("channel") or info.get("uploader"), info.get("channel_id"),
                 iso(pub) if pub else None, info.get("duration"), info.get("view_count"), row["id"]))
            if again:
                db.kv_set(ctx.db, f"redownload_only:{row['id']}", "")
            ctx.db.commit()
            ctx.log.info("downloaded %s (%s)%s", row["video_id"], info.get("title"), " again for re-render" if again else "")
            n += 1
        except Exception as e:
            k = f"dl_attempts:{row['id']}"
            a = int(db.kv_get(ctx.db, k, "0")) + 1
            db.kv_set(ctx.db, k, str(a))
            ctx.log.warning("download %s failed (attempt %d): %s", row["video_id"], a, str(e)[:300])
            if a >= 3:
                ctx.db.execute("UPDATE sources SET status='failed', error=? WHERE id=?", (str(e)[:500], row["id"]))
                ctx.db.commit()
                if int(row["priority"] or 0) >= 10:  # a video you sent from Telegram: tell you, with a retry button
                    from ..services import telegram
                    db.kv_set(ctx.db, k, "0")
                    telegram.send(f"❌ Couldn't download {row['title'] or row['video_id']}\n{str(e)[:250]}",
                                  [[("🔁 Try again", f"rs:{row['id']}"), ("🩺 Health check", "v:health")]])
    return n
