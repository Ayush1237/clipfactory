"""longscan: smart clipping of very long videos / stream VODs (e.g. 24 h) WITHOUT downloading the whole video.

1. Read metadata only (duration + YouTube "Most replayed" heatmap).
2. Optional cheap audio-only pass (~0.5 GB for 24 h) -> loudness every few seconds (hype, shouting, laughter).
3. Pick the N hottest windows (default 8 x 4 min, spread out), download ONLY those parts in HD.
4. Each window becomes its own source (status 'downloaded') and flows through the normal pipeline.
Videos shorter than long_video.min_hours are left to the normal download stage."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .. import db
from ..context import Ctx
from ..services import ffmpeg, telegram
from ..util import write_json

FORMAT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"


def rms_series(path: Path, step: float = 5.0, rate: int = 8000) -> list[tuple[float, float]]:
    """Loudness (dBFS) every `step` seconds, streaming (constant memory even for 24 h of audio)."""
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1",
                          "-ar", str(rate), "-f", "s16le", "-"], stdout=subprocess.PIPE)
    chunk = int(step * rate) * 2
    out, t = [], 0.0
    while True:
        buf = p.stdout.read(chunk)
        if not buf:
            break
        a = np.frombuffer(buf, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(a * a))) if a.size else 0.0
        out.append((t, 20 * np.log10(max(rms, 1.0) / 32768.0)))
        t += step
    p.wait()
    return out


def pick_windows(duration: float, heatmap: list | None, loud: list | None, n: int = 8, win: float = 240.0,
                 gap: float = 720.0, skip_start: float = 300.0, step: float = 10.0) -> list[tuple[float, float]]:
    """Top-n non-overlapping windows from heatmap (60%) + loudness peaks (40%)."""
    grid = np.arange(0, max(duration, step), step)
    heat = np.zeros(len(grid))
    for h in heatmap or []:
        a, b = int(h["start_time"] / step), int(h["end_time"] / step) + 1
        heat[a:b] = np.maximum(heat[a:b], h["value"])
    lz = np.zeros(len(grid))
    if loud:
        t, v = np.array(loud).T
        lv = np.interp(grid, t, v)
        lz = np.clip((lv - lv.mean()) / (lv.std() + 1e-6), 0, 3)
    norm = lambda x: (x - x.min()) / (x.max() - x.min()) if x.max() > x.min() else np.zeros_like(x)  # noqa: E731
    score = (0.6 * norm(heat) + 0.4 * norm(lz)) if heat.any() else norm(lz)
    k = max(1, int(60 / step))
    score = np.convolve(score, np.ones(k) / k, mode="same")
    score[grid < skip_start] = -1  # skip "starting soon" intro
    picks: list[tuple[float, float]] = []
    s = score.copy()
    for _ in range(n):
        i = int(np.argmax(s))
        if s[i] <= 0 and picks:
            break
        c = grid[i]
        a = max(0.0, c - win * 0.4)
        b = min(duration, a + win)
        picks.append((round(a, 1), round(b, 1)))
        s[np.abs(grid - c) < gap] = -1
    if len(picks) < max(1, n // 2):  # weak signals: spread the rest evenly so we still get variety
        for c in np.linspace(skip_start + win, duration - win, n):
            if len(picks) >= n:
                break
            if all(abs(c - (a + b) / 2) >= gap for a, b in picks):
                picks.append((round(max(0.0, c - win / 2), 1), round(min(duration, c + win / 2), 1)))
    return sorted(picks)


def _ydl(opts: dict, url: str, download: bool = True) -> dict:
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, **opts}) as y:
        return y.extract_info(url, download=download)


def _finish_mp4(d: Path) -> Path:
    mp4 = d / "source.mp4"
    if mp4.exists():
        return mp4
    cands = [c for c in d.glob("source.*") if c.suffix in (".mkv", ".webm", ".mp4")]
    if not cands:
        raise RuntimeError("section download produced no video")
    ffmpeg.run(["-i", cands[0], "-c", "copy", mp4])
    cands[0].unlink()
    return mp4


def process_long(ctx: Ctx, row, info: dict, lc: dict) -> int:
    from yt_dlp.utils import download_range_func
    vid, dur = row["video_id"], float(info["duration"])
    d = ctx.data / "sources" / vid
    d.mkdir(parents=True, exist_ok=True)
    loud = []
    if lc.get("audio_scan", True):
        try:
            _ydl({"format": "bestaudio[abr<=70]/worstaudio/bestaudio", "outtmpl": str(d / "scan.%(ext)s")}, row["url"])
            audio = next(iter(sorted(d.glob("scan.*"))), None)
            if audio:
                loud = rms_series(audio)
                audio.unlink(missing_ok=True)
        except Exception as e:
            ctx.log.warning("longscan audio pass failed for %s: %s", vid, str(e)[:200])
    wins = pick_windows(dur, info.get("heatmap"), loud, n=int(lc.get("windows", 8)),
                        win=float(lc.get("window_minutes", 4)) * 60, gap=float(lc.get("min_gap_minutes", 12)) * 60)
    made = 0
    for a, b in wins:
        cvid = f"{vid}_{int(a)}"
        if ctx.db.execute("SELECT 1 FROM sources WHERE video_id=?", (cvid,)).fetchone():
            continue
        cd = ctx.data / "sources" / cvid
        cd.mkdir(parents=True, exist_ok=True)
        try:
            _ydl({"format": FORMAT, "merge_output_format": "mp4", "outtmpl": str(cd / "source.%(ext)s"),
                  "download_ranges": download_range_func(None, [(a, b)]), "force_keyframes_at_cuts": False,
                  "retries": 3, "fragment_retries": 3}, row["url"])
            _finish_mp4(cd)
        except Exception as e:
            ctx.log.warning("longscan section %s failed: %s", cvid, str(e)[:200])
            continue
        hh = f"{int(a // 3600)}:{int(a % 3600 // 60):02d}:{int(a % 60):02d}"
        heat = [{"start_time": h["start_time"] - a, "end_time": h["end_time"] - a, "value": h["value"]}
                for h in info.get("heatmap") or [] if h["end_time"] > a and h["start_time"] < b]
        title = f"{info.get('title') or row['title'] or vid} ({hh})"
        write_json(cd / "info.json", {"id": cvid, "title": title, "channel": info.get("channel"),
                                      "duration": b - a, "heatmap": heat, "chapters": None, "parent": vid,
                                      "offset": a})
        ctx.db.execute(
            "INSERT INTO sources(platform,video_id,url,title,channel_id,channel_name,published_at,duration_s,views,score,"
            "profile,rights_basis,rights_note,priority,status,local_dir) "
            "VALUES('youtube',?,?,?,?,?,?,?,?,?,?,?,?,?,'downloaded',?)",
            (cvid, f"https://www.youtube.com/watch?v={vid}&t={int(a)}s", title, info.get("channel_id") or row["channel_id"],
             info.get("channel") or row["channel_name"], row["published_at"], b - a, info.get("view_count"),
             row["score"], row["profile"], row["rights_basis"], row["rights_note"], row["priority"], str(cd)))
        ctx.db.commit()
        made += 1
    ctx.db.execute("UPDATE sources SET status='mined', title=COALESCE(title,?), channel_name=COALESCE(channel_name,?), "
                   "duration_s=?, error=? WHERE id=?",
                   (info.get("title"), info.get("channel"), dur, f"long video: {made} hot windows clipped", row["id"]))
    ctx.db.commit()
    total_min = sum(b - a for a, b in wins) / 60
    ctx.log.info("longscan %s: %.1f h video -> %d windows (%.0f min downloaded)", vid, dur / 3600, made, total_min)
    telegram.send(f"🎯 Long video ({dur / 3600:.1f} h): picked {made} hot moments, downloading only "
                  f"{total_min:.0f} min instead of the whole thing.")
    return made


def _longform_on(ctx: Ctx) -> dict | None:
    """v3.4 'watch, don't download' engine when Gemini is set up; else None (old loudness-window method)."""
    try:
        from ..v2 import cfg as v2cfg
        from ..v2.gemini import Gemini
        L = v2cfg(ctx).get("longform", {})
        return L if L.get("enabled", True) and Gemini(ctx).available() else None
    except Exception:
        return None


def _saver_fallback(ctx: Ctx, row) -> None:
    """Saver-mode live stream whose replay never appeared (YouTube may not save streams over 12 h):
    after 24 h, make the reels from the lighter live recording instead."""
    import json as _json
    from datetime import timedelta

    from ..util import parse_iso, utcnow
    hints = _json.loads(db.kv_get(ctx.db, f"live_hints:{row['video_id']}") or "{}")
    if not hints.get("ended") or utcnow() - parse_iso(hints["ended"]) < timedelta(hours=24):
        return
    from .live import render_saved
    n = render_saved(ctx, row, hints)
    db.kv_set(ctx.db, f"live_hints:{row['video_id']}", "")
    telegram.send(f"ℹ️ YouTube didn't publish the replay of {(row['title'] or row['video_id'])[:50]}, so {n} reels "
                  "are made from the lighter live recording.")


def run(ctx: Ctx) -> int:
    lc = ctx.cfg.get("long_video", {})
    if not lc.get("enabled", True):
        return 0
    L = _longform_on(ctx)
    min_s = float((L or lc).get("min_hours", 1.5)) * 3600
    rows = ctx.db.execute("SELECT * FROM sources WHERE status IN ('approved','scanning') AND platform='youtube' "
                          "ORDER BY status='scanning' DESC, priority DESC, score DESC LIMIT 12").fetchall()
    # pass 1 (cheap): check every new video's length, so short ones go to the normal download right away
    longs = []
    for row in rows:
        if db.kv_get(ctx.db, f"longscan_short:{row['id']}"):
            continue
        try:
            info = _ydl({"skip_download": True}, row["url"], download=False)
        except Exception as e:
            ctx.log.warning("longscan info failed for %s: %s", row["video_id"], str(e)[:200])
            _saver_fallback(ctx, row)
            continue
        if float(info.get("duration") or 0) < min_s and row["status"] != "scanning":
            db.kv_set(ctx.db, f"longscan_short:{row['id']}", "1")  # normal download stage handles it
            continue
        longs.append((row, info))
    # pass 2: work on ONE long video per tick (resumes where it stopped), so the laptop stays responsive
    n = 0
    from .live import _RECORDERS
    if _RECORDERS:
        return 0  # a live stream is being clipped right now: long replays wait (live first)
    for row, info in longs[:1]:
        try:
            if L:
                from ..v2 import longform
                n += longform.process(ctx, row, info)
            else:
                n += process_long(ctx, row, info, lc)
        except Exception as e:
            ctx.log.exception("longscan %s failed", row["video_id"])
            ctx.db.execute("UPDATE sources SET status='failed', error=? WHERE id=?", (str(e)[:500], row["id"]))
            ctx.db.commit()
    return n
