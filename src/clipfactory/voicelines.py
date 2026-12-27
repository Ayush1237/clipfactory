"""Your own voice at the start of reels (the "original layer" YouTube and Instagram reward).

Send a voice note to the Telegram bot ("Bhai ye dekho kya hua!") -> it's cleaned (loudness, silence trimmed) and
saved in data/voice/. New reels start with one of your lines (rotating), with the game audio ducked under it.
"""
from __future__ import annotations

from pathlib import Path

from . import db
from .services import ffmpeg


def folder(ctx) -> Path:
    d = ctx.data / "voice"
    d.mkdir(parents=True, exist_ok=True)
    return d


def listed(ctx) -> list[Path]:
    return sorted(folder(ctx).glob("intro_*.wav"))


def enabled(ctx) -> bool:
    return (db.kv_get(ctx.db, "voice_intro") or "on") == "on"


def save(ctx, src: Path) -> Path:
    """Telegram voice note (ogg/opus) -> clean 44.1 kHz stereo wav, max 4 s, silence trimmed, -16 LUFS."""
    n = max([int(p.stem.split("_")[1]) for p in listed(ctx)] + [0]) + 1
    out = folder(ctx) / f"intro_{n:02d}.wav"
    ffmpeg.run(["-i", src, "-af",
                "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
                "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.1,areverse,"
                "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=7",
                "-t", "4", "-ar", "44100", "-ac", "2", out])
    if ffmpeg.duration(out) < 0.4:
        out.unlink(missing_ok=True)
        raise ValueError("the voice note was empty or too quiet")
    return out


def pick(ctx, seed: int) -> Path | None:
    files = listed(ctx)
    if not files or not enabled(ctx):
        return None
    return files[seed % len(files)]


def remove(ctx, name: str) -> bool:
    p = folder(ctx) / name
    if p.exists() and p.parent == folder(ctx):
        p.unlink()
        return True
    return False
