"""review: AI content reviewer + editor (runs after QA, before scheduling).

ONE Gemini vision call per source video reviews all its clips together (3 small frames each + hook + opening line).
Each clip gets a viral-potential score. Weak clips are re-edited once (better hook / other style) or dropped.
The scheduler puts the highest-scored clips in the best slots. No API key / budget -> clips pass unreviewed."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from ..context import Ctx
from ..services import ffmpeg
from ..services.llm import LLM
from ..util import read_json

PROMPT = """You are a senior short-form content strategist and editor (Instagram Reels / YouTube Shorts, Indian audience,
Hinglish OK). Review these finished vertical clips BEFORE they are posted. For each clip you get 3 frames
(at 0.4s = what people see while scrolling, ~2s, and mid-clip), the on-screen hook/headline, and the opening words.

Judge like the algorithm and a bored scroller:
- stop power of the first frame + hook (would you stop scrolling?)
- hook fit: does the clip clearly deliver what the hook promises? (misleading = bad, hurts reach)
- readability: is on-screen text readable, not covering faces/action, not cut off?
- standalone value: understandable without context, payoff inside the clip
Be strict: 5 = average, 8+ = genuinely likely to outperform.

Clips:
{clips}

Return a JSON array, one object per clip:
[{{"clip_id":1,"score":1-10,"stop_power":1-10,"hook_fit":1-10,"readability":1-10,
"issues":["short phrases"],"fix":"none|better_hook|switch_style|reject","better_hook":"max 8 words, only if fix=better_hook"}}]"""


def _frames(path: Path, dur: float, out_dir: Path, rid: int) -> list[Path]:
    out = []
    for i, t in enumerate((0.4, min(2.0, dur * 0.3), dur * 0.6)):
        f = out_dir / f"rv_{rid}_{i}.jpg"
        try:
            ffmpeg.extract_frame(path, t, f, width=288)
            out.append(f)
        except ffmpeg.FFmpegError:
            pass
    return out


def _opening(source, clip) -> str:
    feats = json.loads(clip["features"] or "{}")
    t = feats.get("transcript") if feats.get("live") else read_json(Path(source["local_dir"] or ".") / "transcript.json", {})
    a = 0.0 if feats.get("live") else clip["start_s"]
    words = [w["w"] for s in (t or {}).get("segments", []) for w in s.get("words") or [] if a <= w["s"] < a + 4]
    return " ".join(words)[:160]


def _set_review(ctx: Ctx, rid: int, review: dict) -> None:
    r = ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()
    v = json.loads(r["variant"] or "{}")
    v["review"] = review
    ctx.db.execute("UPDATE renders SET variant=? WHERE id=?", (json.dumps(v), rid))


def apply(ctx: Ctx, clip_id: int, renders: list, rv: dict, min_score: float) -> str:
    """Apply one clip's review. Returns 'keep' | 'retry' | 'reject'."""
    score = float(rv.get("score") or 0)
    retried = any(json.loads(r["variant"] or "{}").get("review_retry") for r in renders)
    if score >= min_score:
        for r in renders:
            _set_review(ctx, r["id"], rv)
        return "keep"
    fix = rv.get("fix") or "none"
    if not retried and fix in ("better_hook", "switch_style"):
        for r in renders:
            v = json.loads(r["variant"] or "{}")
            v.update({"review_retry": 1, "prev_review": rv})
            if fix == "better_hook" and rv.get("better_hook"):
                v["hook_override"] = rv["better_hook"]
            if fix == "switch_style":
                v["style_override"] = "clean" if v.get("edit_style") != "clean" else "reaction_pro"
            ctx.db.execute("UPDATE renders SET status='pending', variant=? WHERE id=?", (json.dumps(v), r["id"]))
        ctx.db.execute("UPDATE clips SET status='proposed' WHERE id=?", (clip_id,))
        return "retry"
    if retried and score >= min_score - 1:  # second chance, nearly good enough: keep for low slots
        for r in renders:
            _set_review(ctx, r["id"], rv)
        return "keep"
    for r in renders:
        ctx.db.execute("UPDATE renders SET status='qa_failed', qa_notes=? WHERE id=?",
                       (f"review {score:.0f}/10: {'; '.join(rv.get('issues') or [])}"[:500], r["id"]))
    return "reject"


def run(ctx: Ctx) -> int:
    rc = ctx.cfg.get("review", {})
    if not rc.get("enabled", True):
        return 0
    rows = ctx.db.execute("""SELECT r.*, c.source_id FROM renders r JOIN clips c ON c.id=r.clip_id
        WHERE r.status='qa_passed' AND r.variant NOT LIKE '%"review":%' ORDER BY r.id""").fetchall()
    by_source: dict[int, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_source[r["source_id"]][r["clip_id"]].append(r)
    llm = LLM(ctx)
    min_score = float(rc.get("min_score", 6))
    cap = int(rc.get("max_calls_per_day", 30))
    tmp = ctx.data / "previews"
    tmp.mkdir(parents=True, exist_ok=True)
    n = 0
    for sid, clips in list(by_source.items())[: int(rc.get("sources_per_run", 3))]:
        source = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
        result = None
        frames_all: list[Path] = []
        if llm.available():
            blocks = []
            for cid, rs in list(clips.items())[:6]:
                clip = ctx.db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
                rep = rs[0]
                fr = _frames(Path(rep["path"]), rep["duration_s"] or 10, tmp, rep["id"])
                if not fr:
                    continue
                first = len(frames_all) + 1
                frames_all += fr
                hooks = sorted({json.loads(r["variant"] or "{}").get("hook_text") or clip["hook_text"] for r in rs})
                blocks.append(f"- clip_id {cid}: images #{first}-#{first + len(fr) - 1}, {rep['duration_s'] or 0:.0f}s, "
                              f"hook(s): {' / '.join(h for h in hooks if h)}, opening words: \"{_opening(source, clip)}\"")
            if blocks:
                result = llm.json(PROMPT.format(clips="\n".join(blocks)), temperature=0.2, images=frames_all,
                                  service="llm_review", cap=cap)
        for f in frames_all:
            f.unlink(missing_ok=True)
        reviews = {int(x["clip_id"]): x for x in result if isinstance(x, dict) and "clip_id" in x} \
            if isinstance(result, list) else {}
        for cid, rs in clips.items():
            rv = reviews.get(cid)
            if rv is None:  # unreviewed (no key, budget, or model skipped it) -> pass through, neutral score
                for r in rs:
                    _set_review(ctx, r["id"], {"score": None, "skipped": True})
                continue
            outcome = apply(ctx, cid, rs, rv, min_score)
            ctx.log.info("review clip %s: %s/10 -> %s %s", cid, rv.get("score"), outcome, rv.get("issues") or "")
            n += 1
        ctx.db.commit()
    return n
