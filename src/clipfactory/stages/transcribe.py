"""transcribe: downloaded -> transcribed. faster-whisper (local, free) with word timestamps.
Long videos: only windows around the hottest moments are transcribed (saves hours of CPU)."""
from __future__ import annotations

from pathlib import Path

from ..context import Ctx
from ..services import ffmpeg
from ..util import read_json, write_json

_MODEL = None


def _model(ctx: Ctx):
    global _MODEL
    if _MODEL is None:
        from faster_whisper import WhisperModel
        tc = ctx.cfg.get("transcription", {})
        device = tc.get("device", "auto")
        _MODEL = WhisperModel(tc.get("model", "small"), device=device,
                              compute_type="int8" if device in ("cpu", "auto") else "float16")
    return _MODEL


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def transcribe_file(ctx: Ctx, audio: Path, language: str | None = None, offset: float = 0.0) -> dict:
    segs, info = _model(ctx).transcribe(str(audio), language=language, word_timestamps=True, vad_filter=True,
                                        beam_size=1)
    out = []
    for s in segs:
        words = [{"w": w.word.strip(), "s": round(w.start + offset, 2), "e": round(w.end + offset, 2),
                  "p": round(w.probability, 2)} for w in (s.words or []) if w.word.strip()]
        out.append({"start": round(s.start + offset, 2), "end": round(s.end + offset, 2),
                    "text": s.text.strip(), "words": words})
    return {"language": info.language, "segments": out}


def hot_windows(src: Path, info: dict, duration: float, n: int = 8, pad: float = 90.0) -> list[tuple[float, float]]:
    """Windows around heatmap peaks (or loudness peaks) for partial transcription."""
    peaks: list[float] = []
    hm = info.get("heatmap") or []
    if hm:
        peaks = [(h["start_time"] + h["end_time"]) / 2 for h in sorted(hm, key=lambda h: -h["value"])[: n * 3]]
    else:
        series = ffmpeg.loudness_series(src, step=2.0)
        peaks = [t for t, _ in sorted(series, key=lambda x: -x[1])[: n * 10]]
    chosen: list[float] = []
    for p in peaks:
        if all(abs(p - c) > pad for c in chosen):
            chosen.append(p)
        if len(chosen) >= n:
            break
    wins = sorted((max(0.0, c - pad), min(duration, c + pad)) for c in chosen)
    merged: list[list[float]] = []
    for a, b in wins:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def run(ctx: Ctx) -> int:
    rows = ctx.db.execute("SELECT * FROM sources WHERE status='downloaded' ORDER BY priority DESC, score DESC "
                          "LIMIT 2").fetchall()
    tc = ctx.cfg.get("transcription", {})
    n = 0
    for row in rows:
        d = Path(row["local_dir"])
        src = d / "source.mp4"
        prof = ctx.cfg["profiles"].get(row["profile"], {})
        try:
            if not whisper_available():
                ctx.log.warning("faster-whisper not installed: no captions/keywords for %s", row["video_id"])
                transcript = {"language": prof.get("language_hint"), "segments": [], "partial": False}
            else:
                dur = row["duration_s"] or ffmpeg.duration(src)
                info = read_json(d / "info.json", {}) or {}
                lang = prof.get("language_hint")
                if dur > float(tc.get("max_full_minutes", 45)) * 60:
                    segs, language = [], lang
                    for a, b in hot_windows(src, info, dur):
                        wav = ffmpeg.extract_audio(src, d / "audio.wav", start=a, dur=b - a)
                        t = transcribe_file(ctx, wav, language, offset=a)
                        language = language or t["language"]
                        segs += t["segments"]
                    transcript = {"language": language, "segments": segs, "partial": True}
                else:
                    wav = ffmpeg.extract_audio(src, d / "audio.wav")
                    transcript = {**transcribe_file(ctx, wav, lang), "partial": False}
            transcript["duration"] = row["duration_s"]
            write_json(d / "transcript.json", transcript)
            (d / "audio.wav").unlink(missing_ok=True)
            ctx.db.execute("UPDATE sources SET status='transcribed', updated_at=datetime('now') WHERE id=?",
                           (row["id"],))
            ctx.db.commit()
            n += 1
        except Exception as e:
            ctx.log.exception("transcribe %s failed", row["video_id"])
            ctx.db.execute("UPDATE sources SET status='failed', error=? WHERE id=?", (str(e)[:500], row["id"]))
            ctx.db.commit()
    return n
