"""Text-to-speech via edge-tts (free, unofficial; failures are non-fatal)."""
from __future__ import annotations

import asyncio
from pathlib import Path

VOICES = {"hi": "hi-IN-MadhurNeural", "hinglish": "hi-IN-MadhurNeural", "en": "en-IN-PrabhatNeural"}


def speak(text: str, out: Path, lang: str = "hinglish", voice: str | None = None, log=None) -> Path | None:
    try:
        import edge_tts
    except ImportError:
        if log:
            log.warning("edge-tts not installed; voice skipped")
        return None
    try:
        asyncio.run(edge_tts.Communicate(text, voice or VOICES.get(lang, VOICES["hinglish"]), rate="+8%").save(str(out)))
        return Path(out) if Path(out).exists() and Path(out).stat().st_size > 0 else None
    except Exception as e:
        if log:
            log.warning("TTS failed: %s", e)
        return None
