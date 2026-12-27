"""Account-safety helpers: profanity masking for burned captions / captions and the audio bleep list.

Instagram limits reach of reels with abusive on-screen text, and YouTube removes ads from Shorts with strong
profanity early on. Spoken gaali stays (that is the vibe of gaming streams) unless fx.bleep is on; the TEXT we
burn into the video and the caption we write are always clean.
"""
from __future__ import annotations

import re

# Roman-Hinglish + English strong words, matched as word stems ("chutiya" also catches "chutiyapa").
# Short ones in _EXACT only match as whole words so "Gandhi", "chutney", "shitty" stay untouched.
# Mild words (bakwas, pagal, kamina) are fine on Instagram and are not listed.
STRONG = [
    "madarchod", "maderchod", "madarchot", "mc", "behenchod", "bhenchod", "behanchod", "bhenchodd", "bc", "bkl",
    "bhosdi", "bhosdike", "bhosda", "bhosad", "chutiya", "chutiye", "chutiyapa", "chut", "lavde", "lawde", "lauda",
    "lavda", "loda", "lode", "lund", "gaand", "gand", "gandu", "randi", "harami", "haramkhor", "jhaat", "jhaatu",
    "tatti", "kutte ki", "kamine", "saala kutta",
    "fuck", "fucking", "fucker", "motherfucker", "shit", "bitch", "bastard", "dick", "pussy", "asshole", "cunt",
    "nigga", "nigger", "retard",
]
_EXACT = {"mc", "bc", "bkl", "gand", "chut", "lode", "loda", "dick", "shit"}  # short ones: whole word only

_pat_exact = re.compile(r"(?<![a-z])(" + "|".join(sorted(_EXACT, key=len, reverse=True)) + r")(?![a-z])", re.I)
_pat_stem = re.compile(r"(?<![a-z])(" + "|".join(re.escape(w) for w in sorted(set(STRONG) - _EXACT, key=len,
                                                                             reverse=True)) + r")[a-z]*", re.I)


def _star(m: re.Match) -> str:
    w = m.group(0)
    return w[0] + "*" * max(2, len(w) - 1)


def mask(text: str) -> str:
    """'bhenchod kya kiya' -> 'b*******  kya kiya' (same length, first letter kept so it still reads)."""
    if not text:
        return text
    return _pat_exact.sub(_star, _pat_stem.sub(_star, text))


def is_strong(word: str) -> bool:
    w = re.sub(r"[^a-z]", "", (word or "").lower())
    return bool(w) and mask(w) != w


def has_strong(text: str) -> bool:
    return mask(text or "") != (text or "")


_URL = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|in|net|org|io|xyz|link|ly|me|gg|co)(?:/\S*)?)", re.I)
_HANDLE = re.compile(r"(?<![\w@])@([A-Za-z0-9._]{2,30})")


def clean_ai_text(text: str, allowed_handles: list[str] | None = None) -> str:
    """Text written by Gemini goes public under your name. Viewer comments and chat are fed to Gemini, so a planted
    comment could try to sneak a link or an @account into a caption: links are removed and @handles kept only if
    they're on your list."""
    if not text:
        return text
    ok = {h.lstrip("@").lower() for h in (allowed_handles or [])}
    t = _URL.sub("", text)
    t = _HANDLE.sub(lambda m: m.group(0) if m.group(1).lower() in ok else m.group(1), t)
    return re.sub(r"[ \t]{2,}", " ", t).strip()
