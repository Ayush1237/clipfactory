"""qa: rendered -> qa_passed | qa_failed | awaiting_approval, plus metadata (title/caption/hashtags)."""
from __future__ import annotations

import json
from pathlib import Path

from .. import approvals, metadata, settings
from ..context import Ctx
from ..services import ffmpeg, telegram
from ..util import iso, utcnow


def check(path: Path, max_len: float, fast: bool = False) -> list[str]:
    problems = []
    info = ffmpeg.probe(path)
    v = ffmpeg.video_stream(info)
    dur = float(info["format"].get("duration", 0))
    if not v or (int(v["width"]), int(v["height"])) != (1080, 1920):
        problems.append("wrong resolution")
    if not (5 <= dur <= max_len + 2):
        problems.append(f"duration {dur:.1f}s out of range")
    if not ffmpeg.has_audio(info):
        problems.append("no audio")
    if Path(path).stat().st_size > 200 * 1024 * 1024:
        problems.append("file too large")
    if fast:
        return problems
    lufs = ffmpeg.integrated_loudness(path)
    if lufs is None or abs(lufs + 14) > 3:
        problems.append(f"loudness {lufs}")
    d = ffmpeg.detect_problems(path)
    if d["black_s"] > 0.10 * dur:
        problems.append(f"black {d['black_s']:.1f}s")
    if d["freeze_s"] > 0.30 * dur:
        problems.append(f"frozen {d['freeze_s']:.1f}s")
    if d["silence_s"] > 0.40 * dur:
        problems.append(f"silent {d['silence_s']:.1f}s")
    return problems


def qa_render(ctx: Ctx, r, fast: bool = False) -> str:
    clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (r["clip_id"],)).fetchone()
    source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (clip["source_id"],)).fetchone()
    acc = next(a for a in ctx.cfg["accounts"] if a["id"] == r["account_id"])
    prof = ctx.cfg["profiles"].get(source["profile"], {})
    variant = json.loads(r["variant"] or "{}")
    max_len = float(ctx.cfg.get("editing", {}).get("max_len", 59))
    problems = check(Path(r["path"]), max_len, fast=fast)
    if problems:
        layout_issue = any(p.startswith(("black", "frozen")) for p in problems)
        if layout_issue and not variant.get("retry") and variant.get("layout") != "blur_fill":
            variant["force_layout"] = "blur_fill"
            ctx.db.execute("UPDATE renders SET status='pending', variant=?, qa_notes=? WHERE id=?",
                           (json.dumps(variant), "; ".join(problems), r["id"]))
            ctx.db.execute("UPDATE clips SET status='proposed' WHERE id=?", (clip["id"],))
            ctx.db.commit()
            return "retry"
        ctx.db.execute("UPDATE renders SET status='qa_failed', qa_notes=? WHERE id=?", ("; ".join(problems), r["id"]))
        ctx.db.commit()
        ctx.log.info("QA failed render %s: %s", r["id"], problems)
        return "qa_failed"
    meta = metadata.build(ctx, clip, source, acc, prof, r["id"], live=bool(json.loads(clip["features"] or "{}").get("live")),
                          hook=variant.get("hook_text"), edits=variant.get("edits"))
    feats = json.loads(clip["features"] or "{}")
    if feats.get("spoiler") and settings.spoiler_policy(ctx) == "hold" and not variant.get("not_before"):
        from datetime import timedelta
        variant["not_before"] = iso(utcnow() + timedelta(days=7))  # big story reveal: give fans a week
        variant["spoiler_hold"] = True
    if acc.get("platform") == "youtube" and float(r["duration_s"] or 0) > 60 and \
            str(feats.get("music") or "none") not in ("none", ""):
        # Shorts over 1 minute with claimed music can't be monetised: keep this one Instagram-only
        ctx.db.execute("UPDATE renders SET status='qa_failed', qa_notes=? WHERE id=?",
                       ("YouTube: over 60 s with game music (claim risk)", r["id"]))
        ctx.db.commit()
        return "qa_failed"
    approval = settings.approval_on(ctx) or bool(variant.get("ask_again"))  # owner asked for a new preview
    status = "awaiting_approval" if approval and not fast else "qa_passed"
    if meta.get("collaborators"):
        variant["collaborators"] = meta["collaborators"]
    if status == "awaiting_approval" and not variant.get("approval_asked_at"):
        variant["approval_asked_at"] = iso(utcnow())  # auto-approve clock (approval.auto_after_hours)
    ctx.db.execute("UPDATE renders SET status=?, title=?, caption=?, description=?, hashtags=?, variant=?, qa_notes=NULL "
                   "WHERE id=?", (status, meta["title"], meta["caption"], meta["description"], meta["hashtags"],
                                  json.dumps(variant), r["id"]))
    ctx.db.commit()
    if status == "awaiting_approval":  # not delivered (offline)? self-heal re-sends it later
        approvals.send_card(ctx, ctx.db.execute("SELECT * FROM renders WHERE id=?", (r["id"],)).fetchone(), variant)
    return status


def auto_approve(ctx: Ctx) -> int:
    """Approval mode while you sleep = nothing posts. Strong reels (score >= auto_min_score) waiting longer than
    auto_after_hours get approved automatically. Off by default; /autoapprove 6 turns it on from Telegram."""
    ac = ctx.cfg.get("approval", {})
    h = settings.auto_approve_hours(ctx)
    if h <= 0:
        return 0
    min_score = float(ac.get("auto_min_score", 8))
    from datetime import timedelta
    from ..util import parse_iso
    n = 0
    for r in ctx.db.execute("SELECT r.id, r.variant, c.score FROM renders r JOIN clips c ON c.id=r.clip_id "
                            "WHERE r.status='awaiting_approval'").fetchall():
        v = json.loads(r["variant"] or "{}")
        asked = parse_iso(v.get("approval_asked_at") or "")
        if asked and utcnow() - asked >= timedelta(hours=h) and float(r["score"] or 0) >= min_score:
            ctx.db.execute("UPDATE renders SET status='qa_passed' WHERE id=? AND status='awaiting_approval'", (r["id"],))
            approvals.close_card(ctx, r["id"], f"✅ Auto-approved after {h:g}h")
            n += 1
    if n:
        ctx.db.commit()
        telegram.send(f"✅ Auto-approved {n} high-score reel(s) that waited {h:g}h+ (/autoapprove off to stop)")
    return n


def run(ctx: Ctx) -> int:
    try:
        auto_approve(ctx)
    except Exception:
        ctx.log.exception("auto-approve failed")
    rows = ctx.db.execute("SELECT * FROM renders WHERE status='rendered' ORDER BY id LIMIT 30").fetchall()
    n = 0
    for r in rows:
        try:
            qa_render(ctx, r)
            n += 1
        except Exception as e:
            ctx.log.exception("QA render %s crashed", r["id"])
            ctx.db.execute("UPDATE renders SET status='qa_failed', qa_notes=? WHERE id=?", (str(e)[:500], r["id"]))
            ctx.db.commit()
    return n
