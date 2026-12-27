"""Hook engine: patterns + your swipe file + your own past winners -> prompt guidance; pick the best candidate
per account (different accounts get different winners = free A/B test)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from . import learn
from .config import ROOT
from .context import Ctx
from .util import read_json

SWIPE = ROOT / "config" / "swipe_hooks.txt"


def patterns() -> list[dict]:
    p = ROOT / "config" / "hooks.yaml"
    try:
        return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("patterns", [])
    except FileNotFoundError:
        return []


def swipe(limit: int = 40) -> list[str]:
    if not SWIPE.exists():
        return []
    lines = [ln.strip() for ln in SWIPE.read_text(encoding="utf-8").splitlines()]
    return [ln for ln in lines if ln and not ln.startswith("#")][-limit:]


def add_swipe(text: str) -> None:
    text = re.sub(r"\s+", " ", text).strip()
    if text and text not in swipe(10_000):
        with SWIPE.open("a", encoding="utf-8") as f:
            f.write(text + "\n")


def winners(ctx: Ctx, n: int = 8) -> list[str]:
    """Your own best-performing hooks (by views), used as examples: the system learns what YOUR audience likes."""
    rows = ctx.db.execute("""
        SELECT r.variant, MAX(m.views) v FROM posts p JOIN renders r ON r.id=p.render_id
        JOIN metrics m ON m.post_id=p.id WHERE p.status='posted' GROUP BY p.id ORDER BY v DESC LIMIT ?""",
                          (n * 2,)).fetchall()
    out = []
    for r in rows:
        h = (read_json_str(r["variant"]) or {}).get("hook_text")
        if h and h not in out:
            out.append(f"{h}  ({int(r['v'] or 0):,} views)")
    return out[:n]


def read_json_str(s: str | None) -> dict | None:
    import json
    try:
        return json.loads(s or "{}")
    except json.JSONDecodeError:
        return None


def prompt_section(ctx: Ctx) -> str:
    pats = patterns()
    learned = learn.load(ctx)
    strat = read_json(ctx.data / "strategy.json", {}) or {}
    lines = ["HOOK WRITING (most important part: the hook decides if people stop scrolling):",
             "Write 5 different hooks per kept clip, each using a different pattern from this list:"]
    for p in pats:
        w = learn.weight(ctx, "hook_pattern", p["name"], learned)
        tag = " [performing well on our accounts]" if w > 1.1 else (" [underperforming lately]" if w < 0.9 else "")
        lines.append(f"- {p['name']}: {p['how']}. e.g. {' | '.join(p.get('examples', [])[:3])}{tag}")
    sw = swipe()
    if sw:
        lines.append("Style references the owner loves (copy the rhythm/punch, NOT the words): " + " | ".join(sw[-25:]))
    win = winners(ctx)
    if win:
        lines.append("Our own past winners: " + " | ".join(win))
    if strat.get("hook_advice"):
        lines.append("Strategist notes from recent results: " + strat["hook_advice"])
    lines.append("Hook rules: max 8 words; concrete (names, places, numbers) beats vague; no 'You won't believe'; "
                 "must be TRUE to what the clip shows/says (if unsure, use question/secret patterns); "
                 "rate each: curiosity 1-10, clarity 1-10, honesty 1-10 (honesty = clip clearly delivers it).")
    return "\n".join(lines)


def score(c: dict, ctx: Ctx | None = None, learned: dict | None = None) -> float:
    try:
        cur, cla, hon = (float(c.get(k, 5) or 5) for k in ("curiosity", "clarity", "honesty"))
    except (TypeError, ValueError):
        cur = cla = hon = 5.0
    if hon < 6:  # never pick a hook the model itself thinks is misleading
        return 0.0
    base = cur * 0.5 + cla * 0.3 + hon * 0.2
    words = len((c.get("text") or "").split())
    if words > 9:
        base -= 1.5
    if ctx is not None:
        base *= learn.weight(ctx, "hook_pattern", c.get("pattern"), learned)
    return round(base, 3)


def ranked(cands: list[dict], ctx: Ctx | None = None) -> list[dict]:
    learned = learn.load(ctx) if ctx else None
    good = [dict(c, s=score(c, ctx, learned)) for c in cands if (c.get("text") or "").strip()]
    return sorted([c for c in good if c["s"] > 0], key=lambda c: -c["s"])


def for_account(feats: dict, clip_hook: str, account_index: int, ctx: Ctx | None = None) -> tuple[str, str | None]:
    """Account 0 gets the best hook, account 1 the 2nd best, etc. (A/B). Falls back to the clip hook."""
    r = ranked(feats.get("hook_candidates") or [], ctx)
    if not r:
        return clip_hook, feats.get("hook_pattern")
    c = r[min(account_index, len(r) - 1, 2)]
    return c["text"].strip(), c.get("pattern")


__all__ = ["patterns", "swipe", "add_swipe", "winners", "prompt_section", "score", "ranked", "for_account", "Path"]
