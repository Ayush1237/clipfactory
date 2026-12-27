"""Learning loop: per-feature weights from post performance (Thompson sampling), stored in data/learned.json."""
from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from statistics import median

from .context import Ctx
from .util import iso, read_json, utcnow, write_json

ARMS = ["layout", "hook_style", "hook_pattern", "edit_style", "length_bucket", "post_hour", "voice", "caption_style",
        "source_channel", "profile"]


def length_bucket(seconds: float) -> str:
    return "short" if seconds <= 25 else "mid" if seconds <= 40 else "long"


def load(ctx: Ctx) -> dict:
    return read_json(ctx.data / "learned.json", {}) or {}


def weight(ctx: Ctx, arm: str, value, learned: dict | None = None) -> float:
    learned = learned if learned is not None else load(ctx)
    return float(learned.get("arms", {}).get(arm, {}).get(str(value), 1.0))


def pick(ctx: Ctx, arm: str, options: list, rng: random.Random, explore: float = 0.2):
    """Choose an option: explore uniformly, otherwise proportional to learned weight."""
    if not options:
        return None
    learned = load(ctx)
    if rng.random() < explore or not learned:
        return rng.choice(options)
    ws = [weight(ctx, arm, o, learned) for o in options]
    return rng.choices(options, weights=ws, k=1)[0]


def features_for_post(row) -> dict:
    variant = json.loads(row["variant"] or "{}")
    feats = json.loads(row["clip_features"] or "{}")
    return {
        "layout": variant.get("layout"),
        "hook_style": feats.get("hook_style"),
        "hook_pattern": variant.get("hook_pattern") or feats.get("hook_pattern"),
        "edit_style": variant.get("edit_style"),
        "length_bucket": length_bucket((row["end_s"] or 0) - (row["start_s"] or 0)),
        "post_hour": row["posted_at"][11:13] if row["posted_at"] else None,
        "voice": str(bool(variant.get("voice"))),
        "caption_style": variant.get("caption_style"),
        "source_channel": row["channel_name"],
        "profile": row["profile"],
    }


def learn(ctx: Ctx, rng: random.Random | None = None) -> dict:
    rng = rng or random.Random()
    rows = ctx.db.execute("""
        SELECT p.id, p.account_id, p.posted_at, r.variant, c.features AS clip_features, c.start_s, c.end_s,
               s.channel_name, s.profile,
               (SELECT m.views FROM metrics m WHERE m.post_id=p.id AND m.age_h BETWEEN 20 AND 120
                ORDER BY ABS(m.age_h-48) LIMIT 1) AS views48
        FROM posts p JOIN renders r ON r.id=p.render_id JOIN clips c ON c.id=r.clip_id
        JOIN sources s ON s.id=c.source_id
        WHERE p.status='posted'""").fetchall()
    rows = [r for r in rows if r["views48"] is not None]
    by_acc = defaultdict(list)
    for r in rows:
        by_acc[r["account_id"]].append(r["views48"])
    med = {a: median(v) for a, v in by_acc.items()}
    stats: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        perf = math.log1p(r["views48"]) - math.log1p(med[r["account_id"]])
        for arm, val in features_for_post(r).items():
            if val not in (None, "", "None"):
                stats[arm][str(val)].append(perf)
    arms = {}
    for arm, vals in stats.items():
        arms[arm] = {}
        for val, perfs in vals.items():
            n = len(perfs)
            mean = sum(perfs) / n
            sample = rng.gauss(mean * n / (n + 3), 1 / math.sqrt(n + 3))  # shrink toward 0 with prior n=3
            arms[arm][val] = round(min(1.5, max(0.5, math.exp(sample * 0.5))), 3)
    out = {"updated": iso(utcnow()), "n_posts": len(rows), "arms": arms,
           "means": {a: {v: round(sum(p) / len(p), 3) for v, p in vals.items()} for a, vals in stats.items()}}
    write_json(ctx.data / "learned.json", out)
    return out
