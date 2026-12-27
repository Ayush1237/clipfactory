"""Meme moments, all made here (no film/TV clips or songs, so nothing gets claimed or muted).

At the funniest second: a big impact-style line ("BRUH.", "YE KYA THA?!"), punch-zoom + shake, a flash and a bass
"boom". Only on funny / fail reels (max one per reel) unless you ask for one in the edit menu ("yaha meme daalo").
"""
from __future__ import annotations

import random

from . import safety, settings

STOCK = ["BRUH.", "YE KYA THA?!", "PLAN FAIL", "EMOTIONAL DAMAGE", "BHAI KYA KAR RAHA HAI", "SKILL ISSUE",
         "NAHI YAAR", "OH NO NO NO", "MISSION IMPOSSIBLE", "GAME OVER?!"]
KINDS = ("funny", "fail", "glitch")


def plan(ctx, kind: str, feats: dict, edits: dict, dur: float, peak: float | None, seed: int) -> dict | None:
    """{t, text} for one meme moment in the final cut, or None."""
    want = edits.get("meme")
    if want == "off":
        return None
    asked = want == "on" or bool(edits.get("meme_text"))
    if not asked and (not settings.memes_on(ctx) or str(kind).lower() not in KINDS):
        return None
    text = edits.get("meme_text") or feats.get("meme") or random.Random(seed).choice(STOCK)
    text = safety.clean_ai_text(safety.mask(str(text))).upper().strip()[:28]
    if not text:
        return None
    t = edits.get("meme_t")
    if t is None:
        t = peak if peak is not None else dur * 0.55
    t = max(0.3, min(float(t), max(0.3, dur - 1.6)))
    return {"t": round(t, 2), "text": text}


def ass_line(m: dict, fmt_time, esc) -> str:
    """Big white impact text with a thick black edge that pops in and shakes for ~1.3 s, mid-frame."""
    t0, t1 = m["t"], m["t"] + 1.3
    anim = (r"\fad(60,160)\fscx150\fscy150\t(0,140,\fscx100\fscy100)\frz-4\t(140,300,\frz3)\t(300,460,\frz-2)"
            r"\t(460,600,\frz0)")
    return (f"Dialogue: 7,{fmt_time(t0)},{fmt_time(t1)},Headline,,0,0,0,,"
            f"{{\\an5\\pos(540,900)\\fs108\\c&H00FFFFFF&\\3c&H00000000&\\bord9\\shad4{anim}}}{esc(m['text'])}")
