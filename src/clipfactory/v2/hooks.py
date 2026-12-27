"""Wires v2 into the existing pipeline WITHOUT editing the old files (safe with local agy changes).

pipeline.py ends with:   from .v2 import hooks as _v2; _v2.install(STAGES, PRODUCTION)

- adds stage "scout" (before transcribe); old transcribe+mine only run when Gemini is unavailable
- renders of v2 clips go through v2.render (EDL + FX + SFX + synced captions); old clips unchanged
- review: v2 clips carry their judge score (Gemini watched the full clip), so the 3-frame review is skipped for them;
  the old "second chance" that let 6/10 clips through is removed (strict min_score)
- schedule: series parts never go out before the previous part, and always in PART order
- QA: allows longer reels (story parts) up to v2.max_len
- longscan (24 h streams): chat replay speed is blended into the hot-window picker"""
from __future__ import annotations

import json

import numpy as np

_INSTALLED = False


def install(STAGES: dict, PRODUCTION: list) -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    from . import cfg as v2cfg
    from . import enabled, scout
    from .gemini import Gemini

    # 1. stage order
    STAGES["scout"] = scout.run
    if "scout" not in PRODUCTION:
        at = PRODUCTION.index("transcribe") if "transcribe" in PRODUCTION else PRODUCTION.index("mine")
        PRODUCTION.insert(at, "scout")
    orig_tr = STAGES["transcribe"]

    def transcribe_guard(ctx):
        if enabled(ctx) and Gemini(ctx).available():
            return 0
        return orig_tr(ctx)
    STAGES["transcribe"] = transcribe_guard

    # 2. render dispatch
    from ..stages import render as rs
    from . import render as v2render
    orig_render_one = rs.render_one

    def render_one(ctx, rrow, clip, source, acc, prof, fast=False, forced_layout=None, prior=None):
        if json.loads(clip["features"] or "{}").get("v2"):
            return v2render.render_one(ctx, rrow, clip, source, acc, prof, fast, forced_layout, prior)
        return orig_render_one(ctx, rrow, clip, source, acc, prof, fast=fast, forced_layout=forced_layout, prior=prior)
    rs.render_one = render_one

    # 3. review: judge score for v2 clips + strict threshold
    from ..stages import review as rv
    orig_review_run = rv.run

    def review_run(ctx):
        rows = ctx.db.execute("""SELECT r.id, r.variant, c.score, c.features FROM renders r JOIN clips c
            ON c.id=r.clip_id WHERE r.status='qa_passed' AND r.variant NOT LIKE '%"review":%'""").fetchall()
        for r in rows:
            f = json.loads(r["features"] or "{}")
            if f.get("v2"):
                v = json.loads(r["variant"] or "{}")
                v["review"] = {"score": round(float(r["score"] or 0), 2), "by": "v2_judge" if f.get("judged") else
                               "v2_map", "issues": f.get("issues") or []}
                ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(v), r["id"]))
        ctx.db.commit()
        return orig_review_run(ctx)
    STAGES["review"] = review_run

    def strict_apply(ctx, clip_id, renders, review, min_score):
        score = float(review.get("score") or 0)
        retried = any(json.loads(r["variant"] or "{}").get("review_retry") for r in renders)
        if score >= min_score:
            for r in renders:
                rv._set_review(ctx, r["id"], review)
            return "keep"
        fix = review.get("fix") or "none"
        second = ctx.cfg.get("review", {}).get("second_chance", False)
        if not retried and fix in ("better_hook", "switch_style"):
            for r in renders:
                v = json.loads(r["variant"] or "{}")
                v.update({"review_retry": 1, "prev_review": review})
                if fix == "better_hook" and review.get("better_hook"):
                    v["hook_override"] = review["better_hook"]
                if fix == "switch_style":
                    v["style_override"] = "clean" if v.get("edit_style") != "clean" else "reaction_pro"
                ctx.db.execute("UPDATE renders SET status='pending', variant=? WHERE id=?", (json.dumps(v), r["id"]))
            ctx.db.execute("UPDATE clips SET status='proposed' WHERE id=?", (clip_id,))
            return "retry"
        if second and retried and score >= min_score - 1:
            for r in renders:
                rv._set_review(ctx, r["id"], review)
            return "keep"
        for r in renders:
            ctx.db.execute("UPDATE renders SET status='qa_failed', qa_notes=? WHERE id=?",
                           (f"review {score:.0f}/10: {'; '.join(review.get('issues') or [])}"[:500], r["id"]))
        return "reject"
    rv.apply = strict_apply

    # 4. schedule: series order
    from ..stages import schedule as sch
    orig_inventory = sch.inventory

    def inventory(ctx, account_id):
        rows = orig_inventory(ctx, account_id)
        out = []
        for row in rows:
            s = (json.loads(row["variant"] or "{}") or {}).get("series")
            if not s or int(s.get("part", 1)) <= 1:
                out.append(row)
                continue
            prev = _series_part(ctx, account_id, s["id"], int(s["part"]) - 1)
            if prev is None or prev["post_status"] is not None or prev["r_status"] in ("qa_failed", "failed"):
                out.append(row)  # previous part already scheduled/posted, or it died -> don't block forever
        return out
    sch.inventory = inventory
    orig_sched_run = STAGES["schedule"]

    def schedule_run(ctx):
        n = orig_sched_run(ctx)
        _reorder_series(ctx)
        return n
    STAGES["schedule"] = schedule_run

    # 5. QA length for longer story parts
    from ..stages import qa
    orig_check = qa.check

    def check(path, max_len, fast=False, _o=orig_check):
        return _o(path, max(float(max_len), 92.0), fast)
    qa.check = check

    # 6. longscan: chat replay blended into the hot-window picker (24 h streams)
    try:
        from ..stages import longscan
    except ImportError:
        return
    from . import signals
    state = {"chat": None}
    orig_rms = longscan.rms_series

    def rms_series(path, step=5.0, rate=8000):
        base = orig_rms(path, step, rate)
        ch = state["chat"]
        if not ch or not base:
            return base
        t = np.array([b[0] for b in base])
        z = 0.6 * signals._z(ch["counts"]) + 0.4 * signals._z(ch["hype"])
        cz = np.interp(t, np.arange(len(z)) * signals.STEP, z, right=0.0)
        return [(float(tt), float(v) + 12.0 * float(c)) for (tt, v), c in zip(base, cz)]
    longscan.rms_series = rms_series
    orig_pl = longscan.process_long

    def process_long(ctx, row, info, lc):
        S = v2cfg(ctx)["scout"]
        if enabled(ctx):  # bigger windows: Gemini watches 20-min pieces, so give it whole scenes / missions
            lo = v2cfg(ctx).get("long_video") or {}
            lc = {**lc, **{k: max(float(lc.get(k, 0) or 0), float(v)) for k, v in lo.items() if k != "min_hours"}}
        if enabled(ctx) and S.get("chat_replay"):
            state["chat"] = signals.chat_series(row["url"], float(info.get("duration") or 0),
                                                float(S.get("chat_budget_minutes", 12)) * 60, log=ctx.log)
        try:
            return orig_pl(ctx, row, info, lc)
        finally:
            state["chat"] = None
    longscan.process_long = process_long
    orig_ls_run = longscan.run

    def longscan_run(ctx):
        if enabled(ctx):  # videos up to a few hours are watched whole by the scout; only real marathons get split
            lo = v2cfg(ctx).get("long_video") or {}
            lv = ctx.cfg.setdefault("long_video", {})
            lv["min_hours"] = max(float(lv.get("min_hours", 1.5) or 1.5), float(lo.get("min_hours", 4)))
        return orig_ls_run(ctx)
    if "longscan" in STAGES:
        STAGES["longscan"] = longscan_run


def _series_part(ctx, account_id: str, sid: str, part: int):
    return ctx.db.execute(
        """SELECT r.id, r.status AS r_status, p.status AS post_status, p.id AS post_id, p.scheduled_at
           FROM renders r JOIN clips c ON c.id=r.clip_id LEFT JOIN posts p ON p.render_id=r.id
           WHERE r.account_id=? AND c.features LIKE ? AND c.features LIKE ?""",
        (account_id, f'%"id": "{sid}"%', f'%"part": {part},%')).fetchone()


def _reorder_series(ctx) -> None:
    """Queued posts of one series swap their times so PART 1 < PART 2 < PART 3 (same slots, right order)."""
    rows = ctx.db.execute("""SELECT p.id, p.account_id, p.scheduled_at, r.variant FROM posts p
        JOIN renders r ON r.id=p.render_id WHERE p.status='queued' AND r.variant LIKE '%"series": {%'""").fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        s = json.loads(r["variant"] or "{}").get("series")
        if s:
            groups.setdefault((r["account_id"], s["id"]), []).append((int(s["part"]), r["id"], r["scheduled_at"]))
    for items in groups.values():
        if len(items) < 2:
            continue
        times = sorted(t for _, _, t in items)
        for (part, pid, _), t in zip(sorted(items), times):
            ctx.db.execute("UPDATE posts SET scheduled_at=? WHERE id=?", (t, pid))
    ctx.db.commit()
