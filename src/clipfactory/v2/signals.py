"""Free crowd + audio signals: past-stream chat replay speed (chat_downloader), loudness, YouTube heatmap.
Combined into a 'hype' curve on a 10 s grid: used to pick which chunks Gemini watches and as hints for it."""
from __future__ import annotations

import re
import time
from pathlib import Path

import numpy as np

STEP = 10.0
HYPE = re.compile(r"(lol|lmao|haha|hehe|😂|🤣|💀|🔥|😱|😭|omg|wtf|pog|clip|gg|bruh|bhai+|op+\b|insane|crazy|"
                  r"noo+|yes+|kya|wow|w\b|goat|legend|\?\?\?|!!!)", re.I)


def chat_series(url: str, duration: float, budget_s: float, start: float = 0.0, log=None) -> dict | None:
    """Messages + hype-messages per 10 s from a finished stream's chat replay. None if no replay/library."""
    try:
        from chat_downloader import ChatDownloader
    except ImportError:
        return None
    n = int(duration / STEP) + 1
    counts, hype = np.zeros(n), np.zeros(n)
    t0, covered, got = time.time(), 0.0, 0
    try:
        chat = ChatDownloader().get_chat(url, start_time=start or None, end_time=start + duration,
                                         message_groups=["messages"], timeout=budget_s)
        for m in chat:
            ts = m.get("time_in_seconds")
            if ts is None:
                continue
            rel = float(ts) - start
            if rel < 0:
                continue
            if rel >= duration:
                break
            i = int(rel / STEP)
            counts[i] += 1
            txt = m.get("message") or ""
            if HYPE.search(txt) or (len(txt) > 4 and txt.isupper()):
                hype[i] += 1
            covered, got = rel, got + 1
            if time.time() - t0 > budget_s:
                break
    except Exception as e:
        if log:
            log.info("chat replay unavailable for %s: %s", url, str(e)[:150])
        if not got:
            return None
    if got < 30:
        return None
    return {"counts": counts, "hype": hype, "covered": covered, "messages": got}


def _z(x: np.ndarray) -> np.ndarray:
    if x.size == 0 or x.std() < 1e-9:
        return np.zeros_like(x)
    return np.clip((x - np.median(x)) / (x.std() + 1e-9), 0, 4) / 4


def hype_curve(duration: float, loud: list | None, heatmap: list | None, chat: dict | None) -> np.ndarray:
    n = int(duration / STEP) + 1
    grid = np.arange(n) * STEP
    parts, weights = [], []
    if loud:
        t, v = np.array(loud).T
        parts.append(_z(np.interp(grid, t, v)))
        weights.append(0.35)
    if heatmap:
        h = np.zeros(n)
        for x in heatmap:
            a, b = int(x["start_time"] / STEP), int(x["end_time"] / STEP) + 1
            h[a:b] = np.maximum(h[a:b], x["value"])
        parts.append(h / (h.max() or 1))
        weights.append(0.25)
    if chat:
        cov = int(chat["covered"] / STEP) + 1
        c = np.zeros(n)
        c[:cov] = 0.6 * _z(chat["counts"][:cov]) + 0.4 * _z(chat["hype"][:cov])
        parts.append(c)
        weights.append(0.5)
    if not parts:
        return np.zeros(n)
    s = sum(w * p for w, p in zip(weights, parts)) / sum(weights)
    return np.convolve(s, np.ones(3) / 3, mode="same")


def peaks(curve: np.ndarray, a: float, b: float, k: int = 6, gap: float = 40.0) -> list[float]:
    """Top-k hype times inside [a, b) (absolute seconds)."""
    i0, i1 = int(a / STEP), min(len(curve), int(b / STEP) + 1)
    if i1 <= i0:
        return []
    seg = curve[i0:i1]
    out: list[float] = []
    for j in np.argsort(-seg):
        if seg[j] <= 0.15:
            break
        t = (i0 + j) * STEP + STEP / 2
        if all(abs(t - o) >= gap for o in out):
            out.append(t)
        if len(out) >= k:
            break
    return sorted(out)


def chunk_scores(curve: np.ndarray, chunks: list[tuple[float, float]]) -> list[float]:
    out = []
    for a, b in chunks:
        seg = curve[int(a / STEP): int(b / STEP) + 1]
        if seg.size == 0:
            out.append(0.0)
            continue
        top = np.sort(seg)[-max(1, seg.size // 5):]
        out.append(float(top.mean()))
    return out


def loudness(path: Path) -> list:
    from ..stages.longscan import rms_series
    try:
        return rms_series(path, step=5.0)
    except Exception:
        return []
