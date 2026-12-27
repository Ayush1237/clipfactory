"""live: watch allowlisted creators' live streams, keep a rolling buffer, detect hype moments
(chat speed + loudness), cut, render fast and post while the stream is still live.

Needs the daemon (recorders live in this process). `clipfactory live <url>` / Telegram /live queue a stream manually."""
from __future__ import annotations

import csv
import json
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from .. import db
from ..context import Ctx
from ..models import RIGHTS_BASIS
from ..services import ffmpeg, telegram
from ..util import iso, parse_iso, utcnow
from . import qa as qa_stage
from . import render as render_stage
from .transcribe import transcribe_file, whisper_available

SEG_S = 10
_RECORDERS: dict[str, "Recorder"] = {}
_LOCK = threading.Lock()


QUALITY = {"hd": "best[height<=1080]/best", "720p": "best[height<=720]/best", "saver": "best[height<=480]/best"}


def live_quality(ctx: Ctx) -> str:
    q = db.kv_get(ctx.db, "live_quality") or ""
    if q not in QUALITY:
        try:
            from ..v2 import cfg as v2cfg
            q = v2cfg(ctx).get("live_ai", {}).get("quality", "720p")
        except Exception:
            q = "720p"
    return q if q in QUALITY else "720p"


class Recorder:
    def __init__(self, ctx: Ctx, vid: str, url: str, source_id: int, profile: str, info: dict | None = None):
        self.vid, self.url, self.source_id, self.profile = vid, url, source_id, profile
        self.quality = live_quality(ctx)
        self.title = (info or {}).get("title") or vid
        self.channel = (info or {}).get("channel") or (info or {}).get("uploader") or ""
        rs = (info or {}).get("release_timestamp") or (info or {}).get("timestamp")
        self.vod_offset = (time.time() - float(rs)) if rs else None  # recording t=0 -> position in the replay
        self.ai_until = 0.0          # stream time analysed by Gemini so far
        self.ai_off_until = 0.0      # quota used up: spike detection until this wall time
        self.clipped: list[dict] = []
        self.saved: list[dict] = []  # saver mode: moments to fetch in HD from the replay later
        self.dir = ctx.data / "live" / vid
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "RECORDING").write_text(iso(utcnow()), encoding="utf-8")
        self.started = time.time()
        self.loud: dict[str, list[tuple[float, float]]] = {}
        self.chat = deque(maxlen=50000)
        self.last_clip_t = -1e9
        self.pending: list[dict] = []
        self.posts_per_acc: dict[str, int] = {}
        self._stop = threading.Event()
        import sys

        from .download import deno_path
        js = ["--js-runtimes", f"deno:{deno_path()}"] if deno_path() else []
        # python -m yt_dlp: the venv's yt-dlp even when its Scripts folder isn't on PATH (run_night.bat)
        self.yt = subprocess.Popen([sys.executable, "-m", "yt_dlp", "-f", QUALITY[self.quality], "-o", "-", "--quiet",
                                    "--no-part", "--no-warnings", *js, url],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.ff = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-c", "copy", "-map", "0",
             "-f", "segment", "-segment_time", str(SEG_S), "-reset_timestamps", "1",
             "-segment_list", str(self.dir / "segments.csv"), "-segment_list_type", "csv",
             str(self.dir / "seg_%06d.ts")], stdin=self.yt.stdout, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._chat_loop, daemon=True).start()

    def _chat_loop(self):
        try:
            from chat_downloader import ChatDownloader
        except ImportError:
            return
        try:
            for msg in ChatDownloader().get_chat(self.url):
                if self._stop.is_set():
                    break
                self.chat.append((time.time(), (msg.get("message") or "")[:80]))
        except Exception:
            pass

    def alive(self) -> bool:
        return self.ff.poll() is None

    def segments(self) -> list[tuple[Path, float, float]]:
        """Completed segments with stream-relative start/end (seconds since recording began)."""
        p = self.dir / "segments.csv"
        if not p.exists():
            return []
        out, t = [], 0.0
        with p.open(encoding="utf-8", errors="replace") as f:
            for row in csv.reader(f):
                if len(row) < 3:
                    continue
                d = float(row[2]) - float(row[1])
                out.append((self.dir / row[0], t, t + d))
                t += d
        return out

    def stop(self):
        self._stop.set()
        for pr in (self.yt, self.ff):
            if pr.poll() is None:
                pr.terminate()
        (self.dir / "RECORDING").unlink(missing_ok=True)


REACT = ("😂", "🤣", "lol", "lmao", "omg", "w ", "clip", "?!", "!!!", "bhai", "op")


def detect(rec: Recorder, cfg: dict) -> dict | None:
    segs = [s for s in rec.segments() if s[0].exists()]
    if len(segs) < 6:
        return None
    for path, a, _ in segs[-18:]:
        if path.name not in rec.loud:
            try:
                rec.loud[path.name] = [(a + t, v) for t, v in ffmpeg.loudness_series(path, step=1.0)]
            except ffmpeg.FFmpegError:
                rec.loud[path.name] = []
    end = segs[-1][2]
    lo = max(0.0, end - 600)
    bins = np.arange(lo, end, SEG_S)
    if len(bins) < 6:
        return None
    loud = np.full(len(bins), np.nan)
    for name, series in rec.loud.items():
        for t, v in series:
            i = int((t - lo) // SEG_S)
            if 0 <= i < len(bins):
                loud[i] = v if np.isnan(loud[i]) else max(loud[i], v)
    loud = np.nan_to_num(loud, nan=np.nanmin(loud) if not np.all(np.isnan(loud)) else -70)
    chat = np.zeros(len(bins))
    for wall, msg in list(rec.chat):
        i = int(((wall - rec.started) - lo) // SEG_S)
        if 0 <= i < len(bins):
            chat[i] += 1 + 0.5 * sum(k in msg.lower() for k in REACT)
    z = lambda x: (x - x.mean()) / (x.std() + 1e-6)  # noqa: E731
    score = 0.4 * z(loud) + (0.6 * z(chat) if chat.sum() > 20 else 0.6 * z(loud))
    lc = cfg.get("live", {})
    recent = [i for i in range(len(bins)) if bins[i] >= end - 180 and bins[i] <= end - 25]
    if not recent:
        return None
    i = max(recent, key=lambda k: score[k])
    peak_t = float(bins[i] + SEG_S / 2)
    if score[i] < float(lc.get("trigger_threshold", 2.5)) or peak_t - rec.last_clip_t < float(lc.get("min_gap_min", 8)) * 60:
        return None
    rec.last_clip_t = peak_t
    return {"peak": peak_t, "start": max(segs[0][1], peak_t - 20), "end": peak_t + 20, "score": float(score[i]),
            "at": iso(utcnow())}


def cut(rec: Recorder, ctx: Ctx, w: dict) -> Path | None:
    segs = [s for s in rec.segments() if s[2] > w["start"] and s[1] < w["end"] and s[0].exists()]
    if not segs or rec.segments()[-1][2] < w["end"]:
        return None  # tail not recorded yet
    lst = rec.dir / f"cut_{int(w['peak'])}.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p, _, _ in segs), encoding="utf-8")
    out = rec.dir / f"clip_{int(w['peak'])}.mp4"
    off = w["start"] - segs[0][1]
    ffmpeg.run(["-f", "concat", "-safe", "0", "-i", lst, "-ss", f"{off:.2f}", "-t", f"{w['end'] - w['start']:.2f}",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-c:a", "aac", "-b:a", "160k", out])
    lst.unlink(missing_ok=True)
    return out


LIVE_HINT = ("This is a LIVE stream that is still going on; this piece starts {at} after we began recording. "
             "Only pick moments that are complete inside this piece.")


def ai_conf(ctx: Ctx) -> dict | None:
    """Gemini watches the live recording piece by piece (v3.4). None = use the old chat/loudness spikes."""
    try:
        from ..v2 import cfg as v2cfg
        from ..v2.gemini import Gemini
        L = v2cfg(ctx).get("live_ai", {})
        return L if L.get("enabled", True) and Gemini(ctx).available("gemini_live") else None
    except Exception:
        return None


def ai_tick(ctx: Ctx, rec: Recorder, L: dict) -> int:
    """When a full piece is recorded, Gemini watches it (360p proxy) and the moments are queued for cutting."""
    import json as _json

    from ..v2 import cfg as v2cfg
    from ..v2 import recipes
    from ..v2.gemini import Gemini
    from ..v2.scout import MAP_PROMPT, _overlap, clamp, parse_t, proxy, score_of, split_risky
    segs = [s for s in rec.segments() if s[0].exists()]
    if not segs:
        return 0
    piece = float(L.get("piece_minutes", 15)) * 60
    rec.ai_until = max(rec.ai_until, segs[0][1])
    end = segs[-1][2]
    if end - rec.ai_until < piece and rec.alive():
        return 0
    a, b = rec.ai_until, min(end, rec.ai_until + piece)
    use = [s for s in segs if s[2] > a and s[1] < b]
    if not use or b - a < 20:
        rec.ai_until = b
        return 0
    V = v2cfg(ctx)
    lengths = V["lengths"]
    lst = rec.dir / f"piece_{int(a)}.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p, _, _ in use), encoding="utf-8")
    joined = rec.dir / f"piece_{int(a)}.mp4"
    px = rec.dir / f"piece_{int(a)}_px.mp4"
    gem = Gemini(ctx)
    try:
        ffmpeg.run(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined], timeout=600)
        proxy(joined, a - use[0][1], b - a, px)
        arcs = ", ".join(getattr(rec, "arcs", [])) or "none yet"
        res = gem.video_json(px, MAP_PROMPT.format(
            k=int(a // piece) + 1, n="(still live)", title=rec.title, channel=rec.channel, desc="live stream",
            hints=LIVE_HINT.format(at=f"{int(a // 3600)}h{int(a % 3600 // 60):02d}m"), arcs=arcs,
            lengths=_json.dumps(lengths)), service="gemini_live")
    finally:
        for f in (lst, joined, px):
            f.unlink(missing_ok=True)
    if not isinstance(res, dict):
        if "used up" in (gem.last_error or ""):
            rec.ai_off_until = time.time() + 3600  # free quota gone: chat/loudness spikes for the next hour
            return 0
        rec.ai_until = b  # Gemini couldn't read this piece: move on
        return 0
    rec.ai_until = b
    rec.arcs = list(dict.fromkeys(getattr(rec, "arcs", []) + [x.get("arc") for x in res.get("arcs") or [] if x.get("arc")]))[-8:]
    moments = []
    for m in res.get("moments") or []:
        s, e, p = parse_t(m.get("start")), parse_t(m.get("end")), parse_t(m.get("peak"))
        if s is None or e is None or e <= s:
            continue
        kind = recipes.normalize_type(m.get("type") or "other")
        s, e = clamp(a + s, a + e, a + p if p is not None else None, kind, lengths, a, b)
        moments.append({**m, "type": kind, "start": s, "end": e, "map_score": score_of(m),
                        "peak": (a + p) if p is not None and s <= a + p <= e else None})
    moments, _risky = split_risky(moments, V.get("safety", {}))
    n = 0
    for m in sorted(moments, key=lambda m: -m["map_score"]):
        if m["map_score"] < float(L.get("min_score", 6.5)) or any(_overlap(m, c) > 0.3 for c in rec.clipped):
            continue
        rec.clipped.append(m)
        w = {"start": max(segs[0][1], m["start"] - 0.5), "end": m["end"] + 0.5, "peak": m.get("peak") or m["start"],
             "score": m["map_score"], "at": iso(utcnow()), "m": m}
        (rec.saved if rec.quality == "saver" else rec.pending).append(w)
        n += 1
    ctx.log.info("live %s: Gemini piece %s-%s -> %d moments", rec.vid, int(a), int(b), n)
    return n


def _live_clip_v2(ctx: Ctx, rec: Recorder, w: dict, media: Path) -> int:
    """A Gemini-found live moment becomes a normal v2 clip (full v2 edit) on its own cut file."""
    from ..v2.scout import _insert
    m = w["m"]
    dur = ffmpeg.duration(media)
    off = w["start"]
    mr = {**m, "start": max(0.0, m["start"] - off), "end": min(dur, m["end"] - off),
          "peak": (m["peak"] - off) if m.get("peak") is not None else None}
    mr["ranges"] = [[mr["start"], mr["end"]]]
    row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (rec.source_id,)).fetchone()
    lang = (ctx.cfg["profiles"].get(rec.profile, {}) or {}).get("language_hint") or "hi"
    cid = _insert(ctx, row, mr, lang, extra={"live": True, "source_path": str(media), "moment_at": w["at"],
                                              "live_score": w["score"]})
    ctx.db.commit()
    return cid


def _can_post_now(ctx: Ctx, rec: Recorder, acc_id: str) -> bool:
    """Live posts still respect: per-stream cap, max per hour, and the account's daily target (warm-up)."""
    from . import schedule
    from ..util import local_now
    L = ai_conf(ctx) or {}
    acc = next((a for a in ctx.cfg["accounts"] if a["id"] == acc_id), {})
    max_stream = int(ctx.cfg.get("live", {}).get("max_posts_per_stream_per_account", 3))
    if L:
        max_stream = max(max_stream, 24)
    if rec.posts_per_acc.get(acc_id, 0) >= max_stream:
        return False
    hour = ctx.db.execute("SELECT COUNT(*) FROM posts WHERE account_id=? AND scheduled_at>=? AND status!='skipped'",
                          (acc_id, iso(utcnow() - __import__("datetime").timedelta(hours=1)))).fetchone()[0]
    if hour >= int((L or {}).get("max_posts_per_hour_per_account", 2)):
        return False
    today = local_now(ctx.cfg).replace(hour=0, minute=0, second=0, microsecond=0)
    day = ctx.db.execute("SELECT COUNT(*) FROM posts WHERE account_id=? AND scheduled_at>=? AND status!='skipped'",
                         (acc_id, iso(today))).fetchone()[0]
    return day < schedule.effective_target(ctx, acc, today.date())


def make_clip_and_post(ctx: Ctx, rec: Recorder, w: dict, media: Path) -> int:
    if w.get("m"):
        from .. import settings
        cid = _live_clip_v2(ctx, rec, w, media)
        clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
        render_stage.process_clip(ctx, clip)
        posted = 0
        for r in ctx.db.execute("SELECT * FROM renders WHERE clip_id=? AND status='rendered'", (cid,)).fetchall():
            if settings.approval_on(ctx):  # you check it first: card on Telegram
                qa_stage.qa_render(ctx, r)
                continue
            if qa_stage.qa_render(ctx, r, fast=True) != "qa_passed":
                continue
            acc = r["account_id"]
            if not _can_post_now(ctx, rec, acc):
                continue  # stays on the shelf; the normal scheduler posts it later
            v = json.loads(r["variant"] or "{}")
            v.update({"live_moment_at": w["at"], "review": v.get("review") or {"score": w["score"], "by": "live"}})
            ctx.db.execute("UPDATE renders SET status='scheduled', variant=? WHERE id=?", (json.dumps(v), r["id"]))
            ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                           (r["id"], acc, next(a["platform"] for a in ctx.cfg["accounts"] if a["id"] == acc),
                            iso(utcnow())))
            rec.posts_per_acc[acc] = rec.posts_per_acc.get(acc, 0) + 1
            posted += 1
        ctx.db.commit()
        return posted
    lc = ctx.cfg.get("live", {})
    dur = ffmpeg.duration(media)
    transcript = {}
    if whisper_available():
        try:
            wav = ffmpeg.extract_audio(media, media.with_suffix(".wav"))
            transcript = transcribe_file(ctx, wav, ctx.cfg["profiles"].get(rec.profile, {}).get("language_hint"))
            wav.unlink(missing_ok=True)
        except Exception as e:
            ctx.log.warning("live transcribe failed: %s", e)
    hooks = lc.get("hooks") or ["🔴 LIVE moment"]
    hook = hooks[int(w["peak"]) % len(hooks)]
    feats = {"live": True, "media": str(media), "transcript": transcript, "hook_style": "live",
             "live_score": w["score"], "moment_at": w["at"]}
    cur = ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,score,hook_text,title,reason,lang,features) "
                         "VALUES(?,?,?,?,?,?,?,?,?)",
                         (rec.source_id, 0.0, round(dur, 2), w["score"], hook, hook, "live spike",
                          transcript.get("language"), json.dumps(feats, ensure_ascii=False)))
    ctx.db.commit()
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cur.lastrowid,)).fetchone()
    render_stage.process_clip(ctx, clip, fast=True)
    posted = 0
    max_per = int(lc.get("max_posts_per_stream_per_account", 3))
    for r in ctx.db.execute("SELECT * FROM renders WHERE clip_id=? AND status='rendered'", (clip["id"],)).fetchall():
        if qa_stage.qa_render(ctx, r, fast=True) != "qa_passed":
            continue
        acc = r["account_id"]
        last = ctx.db.execute("""SELECT MAX(p.scheduled_at) FROM posts p JOIN renders r2 ON r2.id=p.render_id
            JOIN clips c ON c.id=r2.clip_id WHERE p.account_id=? AND c.features LIKE '%"live": true%'""", (acc,)).fetchone()[0]
        recent_ok = not last or (utcnow() - parse_iso(last)).total_seconds() > 20 * 60
        if rec.posts_per_acc.get(acc, 0) >= max_per or not recent_ok:
            continue
        v = json.loads(r["variant"] or "{}")
        v["live_moment_at"] = w["at"]
        ctx.db.execute("UPDATE renders SET status='scheduled', variant=? WHERE id=?", (json.dumps(v), r["id"]))
        ctx.db.execute("INSERT INTO posts(render_id,account_id,platform,scheduled_at) VALUES(?,?,?,?)",
                       (r["id"], acc, next(a["platform"] for a in ctx.cfg["accounts"] if a["id"] == acc), iso(utcnow())))
        rec.posts_per_acc[acc] = rec.posts_per_acc.get(acc, 0) + 1
        posted += 1
    ctx.db.commit()
    return posted


def _ring_buffer(rec: Recorder, minutes: float) -> None:
    segs = rec.segments()
    if not segs:
        return
    keep_from = segs[-1][2] - minutes * 60
    if getattr(rec, "ai_active", False):
        keep_from = min(keep_from, rec.ai_until - 5)  # never delete what Gemini hasn't watched yet
    protect = [(w["start"], w["end"]) for w in rec.pending + rec.saved]
    for p, a, b in segs:
        if b < keep_from and not any(b > s and a < e for s, e in protect):
            p.unlink(missing_ok=True)


def _is_live(url: str) -> dict | None:
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
            info = y.extract_info(url, download=False)
        if info.get("is_live") or info.get("live_status") == "is_live":
            return info
    except Exception:
        return None
    return None


def _start(ctx: Ctx, info: dict, profile: str, rights: str, note: str = "") -> None:
    vid = info["id"]
    if vid in _RECORDERS:
        return
    url = info.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
    ctx.db.execute("INSERT OR IGNORE INTO sources(platform,video_id,url,title,channel_id,channel_name,profile,"
                   "rights_basis,rights_note,priority,status,local_dir) VALUES('youtube_live',?,?,?,?,?,?,?,?,5,'live',?)",
                   (vid, url, info.get("title"), info.get("channel_id"), info.get("channel") or info.get("uploader"),
                    profile, rights, note, str(ctx.data / "live" / vid)))
    ctx.db.commit()
    sid = ctx.db.execute("SELECT id FROM sources WHERE video_id=?", (vid,)).fetchone()[0]
    _RECORDERS[vid] = Recorder(ctx, vid, url, sid, profile, info)
    q = _RECORDERS[vid].quality
    ctx.log.info("🔴 recording live %s (%s) at %s", vid, info.get("channel"), q)
    telegram.send(f"🔴 Watching live: {info.get('channel')} – {info.get('title')}\nRecording at {q}"
                  + {"hd": " (about 2-3 GB per hour)", "720p": " (about 1-1.5 GB per hour)",
                     "saver": " (about 0.3 GB per hour; HD clips come from the replay later)"}[q]
                  + ". Gemini checks every piece and I post the best moments while it's live.",
                  [[("⏹ Stop recording", f"lvstop:{vid}"), ("📊 Status", "v:status")]])


def _watch(ctx: Ctx) -> None:
    lc = ctx.cfg.get("live", {})
    maxc = int(lc.get("max_concurrent", 1))
    reqs = json.loads(db.kv_get(ctx.db, "live_requests", "[]") or "[]")
    left = []
    for r in reqs:
        if len(_RECORDERS) >= maxc:
            left.append(r)
            continue
        info = _is_live(r["url"])
        if info:
            _start(ctx, info, r["profile"], r["rights"], "manual /live")
        elif time.time() - r.get("t", 0) < 3 * 3600:
            left.append(r)  # not live yet: keep checking for 3h
    db.kv_set(ctx.db, "live_requests", json.dumps(left))
    every = float(lc.get("check_every_min", 5)) * 60
    from .channels import listed
    for ch in listed(ctx):  # channels added from Telegram (/watch)
        if len(_RECORDERS) >= maxc:
            break
        k = f"live_check:{ch['id']}"
        if time.time() - float(db.kv_get(ctx.db, k, "0")) < every:
            continue
        db.kv_set(ctx.db, k, str(time.time()))
        info = _is_live(f"https://www.youtube.com/channel/{ch['id']}/live")
        if info and info.get("id") not in _RECORDERS:
            _start(ctx, info, ch.get("profile") or (ctx.profile_names() or ["gta6"])[0], ch.get("rights") or
                   "permission", "watched channel")
    for pname in ctx.profile_names():
        for ch in ctx.cfg["profiles"].get(pname, {}).get("allowed_channels") or []:
            if not ch.get("live") or ch.get("rights_basis") not in RIGHTS_BASIS or len(_RECORDERS) >= maxc:
                continue
            k = f"live_check:{ch['channel_id']}"
            if time.time() - float(db.kv_get(ctx.db, k, "0")) < every:
                continue
            db.kv_set(ctx.db, k, str(time.time()))
            info = _is_live(f"https://www.youtube.com/channel/{ch['channel_id']}/live")
            if info:
                _start(ctx, info, pname, ch["rights_basis"], ch.get("proof", ""))


def run(ctx: Ctx) -> int:
    if not ctx.cfg.get("live", {}).get("enabled"):
        return 0
    with _LOCK:
        _watch(ctx)
        n = 0
        L = ai_conf(ctx)
        for vid, rec in list(_RECORDERS.items()):
            try:
                rec.ai_active = bool(L and time.time() > rec.ai_off_until)
                if rec.ai_active:
                    ai_tick(ctx, rec, L)
                else:
                    w = detect(rec, ctx.cfg)
                    if w:
                        rec.pending.append(w)
                for w in list(rec.pending):
                    media = cut(rec, ctx, w)
                    if media is None and rec.alive():
                        continue
                    rec.pending.remove(w)
                    if media:
                        n += make_clip_and_post(ctx, rec, w, media)
                _ring_buffer(rec, float(ctx.cfg.get("live", {}).get("buffer_minutes", 20)))
                if not rec.alive():
                    if L and rec.ai_until < (rec.segments() or [(None, 0, 0)])[-1][2] - 20:
                        ai_tick(ctx, rec, L)  # last partial piece
                        for w in list(rec.pending):
                            media = cut(rec, ctx, w)
                            rec.pending.remove(w)
                            if media:
                                n += make_clip_and_post(ctx, rec, w, media)
                    rec.stop()
                    _RECORDERS.pop(vid, None)
                    end_of_stream(ctx, rec)
                    ctx.log.info("live %s ended", vid)
            except Exception:
                ctx.log.exception("live %s tick failed", vid)
        return n


def end_of_stream(ctx: Ctx, rec: Recorder) -> None:
    """Saver mode: the moments were found on a 360-480p recording. Fetch them in HD from the replay later
    (longform uses these hints); keep small low-res cuts in case YouTube never saves the replay (>12 h streams)."""
    if not rec.saved:
        ctx.db.execute("UPDATE sources SET status='mined' WHERE id=?", (rec.source_id,))
        ctx.db.commit()
        telegram.send(f"⏹ Live ended: {rec.title[:60]}. Posted {sum(rec.posts_per_acc.values())} reel(s) during it.")
        return
    saved = []
    for i, w in enumerate(rec.saved):
        try:
            media = cut(rec, ctx, w)
        except Exception:
            media = None
        saved.append({"m": w["m"], "start": w["start"], "end": w["end"], "score": w["score"], "at": w["at"],
                      "fallback": str(media) if media else None})
    db.kv_set(ctx.db, f"live_hints:{rec.vid}", json.dumps({"offset": rec.vod_offset, "ended": iso(utcnow()),
                                                          "moments": saved}))
    ctx.db.execute("UPDATE sources SET platform='youtube', status='approved', priority=10 WHERE id=?",
                   (rec.source_id,))
    ctx.db.commit()
    telegram.send(f"⏹ Live ended: {rec.title[:60]}. Gemini marked {len(saved)} moments. I'll download them in HD "
                  "from the replay as soon as YouTube publishes it (if YouTube doesn't save it, I use the lighter "
                  "recording instead).")


def render_saved(ctx: Ctx, row, hints: dict) -> int:
    """No replay appeared: make reels from the low-res live cuts we kept."""
    from ..v2.scout import _insert
    n = 0
    lang = (ctx.cfg["profiles"].get(row["profile"], {}) or {}).get("language_hint") or "hi"
    for h in hints.get("moments") or []:
        f = h.get("fallback")
        if not f or not Path(f).exists():
            continue
        dur = ffmpeg.duration(Path(f))
        m = h["m"]
        off = h["start"]
        mr = {**m, "start": max(0.0, m["start"] - off), "end": min(dur, m["end"] - off),
              "peak": (m["peak"] - off) if m.get("peak") is not None else None}
        mr["ranges"] = [[mr["start"], mr["end"]]]
        _insert(ctx, row, mr, lang, extra={"live": True, "source_path": f, "lowres": True})
        n += 1
    ctx.db.execute("UPDATE sources SET status='mined' WHERE id=?", (row["id"],))
    ctx.db.commit()
    return n


def queue_live(ctx: Ctx, url: str, profile: str, rights: str) -> None:
    reqs = json.loads(db.kv_get(ctx.db, "live_requests", "[]") or "[]")
    reqs.append({"url": url, "profile": profile, "rights": rights, "t": time.time()})
    db.kv_set(ctx.db, "live_requests", json.dumps(reqs))
