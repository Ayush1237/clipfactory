"""mine: transcribed -> mined. Free signals find candidate moments; ONE optional LLM call ranks them and
writes hooks, titles and Hinglish lines. Works without any API key (heuristic fallback)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from .. import hooks, learn
from ..context import Ctx
from ..services import ffmpeg
from ..services.llm import LLM
from ..util import read_json, seeded

STEP = 0.5
WEIGHTS = {"heat": 0.35, "loud": 0.20, "speech": 0.15, "kw": 0.15, "scene": 0.15}
REACTION = re.compile(r"[!?]|\b(wow|omg|bro|what|insane|crazy|bhai|kya|arre|haha|lol)\b", re.I)


def _norm(x: np.ndarray) -> np.ndarray:
    if x.size == 0 or np.allclose(x.max(), x.min()):
        return np.zeros_like(x)
    return (x - x.min()) / (x.max() - x.min())


def _smooth(x: np.ndarray, sec: float = 2.0) -> np.ndarray:
    k = max(1, int(sec / STEP))
    return np.convolve(x, np.ones(k) / k, mode="same")


def compute_signals(src: Path, duration: float, transcript: dict, info: dict, prof: dict,
                    scenes: bool = True) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    n = max(1, int(duration / STEP) + 1)
    grid = np.arange(n) * STEP
    sig = {k: np.zeros(n) for k in WEIGHTS}
    for h in info.get("heatmap") or []:
        a, b = int(h["start_time"] / STEP), int(h["end_time"] / STEP) + 1
        sig["heat"][a:b] = np.maximum(sig["heat"][a:b], h["value"])
    try:
        ls = ffmpeg.loudness_series(src, step=STEP)
        if ls:
            t, v = np.array(ls).T
            lv = np.interp(grid, t, v)
            z = (lv - lv.mean()) / (lv.std() + 1e-6)
            sig["loud"] = np.clip(z, 0, 3) / 3
    except ffmpeg.FFmpegError:
        pass
    kws = [k.lower() for k in prof.get("moment_hints_keywords") or []]
    for seg in transcript.get("segments", []):
        a, b = int(seg["start"] / STEP), int(seg["end"] / STEP) + 1
        dur = max(seg["end"] - seg["start"], 0.5)
        txt = seg["text"].lower()
        rate = len(seg.get("words") or txt.split()) / dur
        sig["speech"][a:b] = np.maximum(sig["speech"][a:b], min(rate / 4.0, 1.0) + 0.3 * len(REACTION.findall(txt)))
        hits = sum(txt.count(k) for k in kws)
        if hits:
            sig["kw"][a:b] += hits
    if scenes and duration <= 7200:
        try:
            for t in ffmpeg.scene_times(src):
                i = int(t / STEP)
                sig["scene"][max(0, i - 10):i + 10] += 1
        except ffmpeg.FFmpegError:
            pass
    for ch in info.get("chapters") or []:
        if any(k in (ch.get("title") or "").lower() for k in kws):
            i = int(ch["start_time"] / STEP)
            sig["kw"][i:i + int(30 / STEP)] += 1
    w = dict(WEIGHTS)
    if not info.get("heatmap"):
        extra = w.pop("heat")
        for k in w:
            w[k] += extra / len(w)
    combined = sum(_norm(sig[k]) * w.get(k, 0) for k in sig)
    return _smooth(combined), sig


def _snap(segs: list[dict], t: float, kind: str, limit: float) -> float:
    if not segs:
        return t
    if kind == "start":
        c = [s["start"] for s in segs if s["start"] <= t and t - s["start"] <= limit]
        return max(c) if c else t
    c = [s["end"] for s in segs if s["end"] >= t and s["end"] - t <= limit]
    return min(c) if c else t


def candidates(combined: np.ndarray, duration: float, segs: list[dict], lengths: list[int],
               max_len: float, min_len: float, k: int = 12) -> list[dict]:
    order = np.argsort(-combined)
    peaks: list[float] = []
    for i in order:
        t = i * STEP
        if all(abs(t - p) > 10 for p in peaks):
            peaks.append(t)
        if len(peaks) >= 40:
            break
    cands = []
    for p in peaks:
        for L in lengths:
            start = max(0.0, _snap(segs, p - 3.0, "start", 6.0))
            end = min(duration, _snap(segs, start + L, "end", 4.0))
            end = min(end, start + max_len)
            if end - start < min_len:
                continue
            a, b = int(start / STEP), max(int(end / STEP), int(start / STEP) + 1)
            win = combined[a:b]
            cands.append({"start": round(start, 2), "end": round(end, 2), "peak": p,
                          "heur": float(win.mean() + 0.5 * win.max())})
    cands.sort(key=lambda c: -c["heur"])
    kept: list[dict] = []
    for c in cands:
        if all(_overlap(c, o) <= 0.3 for o in kept):
            kept.append(c)
        if len(kept) >= k:
            break
    for i, c in enumerate(kept):
        c["id"] = i
    return kept


def _overlap(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    return inter / min(a["end"] - a["start"], b["end"] - b["start"])


def window_text(segs: list[dict], a: float, b: float, limit: int = 600) -> str:
    return " ".join(s["text"] for s in segs if s["end"] > a and s["start"] < b)[:limit]


def build_prompt(source, prof: dict, personas: list[str], cands: list[dict], segs: list[dict], hindi: bool,
                 hook_guide: str = "") -> str:
    items = [{"id": c["id"], "start": c["start"], "end": c["end"], "text": window_text(segs, c["start"], c["end"])}
             for c in cands]
    hl = ('"hinglish_lines":[{"s":<abs start sec>,"e":<abs end sec>,"text":"natural Roman-script Hinglish"}]'
          if hindi else '"hinglish_lines":[]')
    return f"""You are a short-form video editor picking the best moments for Instagram Reels / YouTube Shorts.
Video: "{source['title']}" by {source['channel_name']}
Content profile: {prof.get('description', '')}
What makes a great moment: {prof.get('moment_hints', '')}
Accounts posting this (tone): {' | '.join(personas)}
Hook/caption language: {prof.get('caption_lang', 'hinglish')} (Hinglish = Hindi words in Roman script mixed with English)

Candidate windows (seconds, with transcript):
{json.dumps(items, ensure_ascii=False)}

Rules: keep a clip only if it works standalone without context and has a strong first 3 seconds.
{hook_guide}
hook_text: your single best hook. title: max 60 chars, can reuse the best hook idea. trim_start/trim_end: seconds to cut from start (>=0) / end (>=0) to tighten.
{"For each kept clip, rewrite each transcript sentence inside the window as natural Hinglish lines with their times." if hindi else ""}

Return JSON array, one object per candidate:
[{{"id":0,"keep":true,"score":1-10,"hook_style":"question|shock|reveal|funny|opinion",
"hook_text":"...","hooks":[{{"text":"...","pattern":"<pattern name>","curiosity":8,"clarity":9,"honesty":9}}],
"title":"...","why":"...","trim_start":0,"trim_end":0,
"emphasis":["1-4 key words to colour-pop in captions (names, numbers, punchlines)"],
"outro_title":"optional 2-3 word end-card title, e.g. the punchline or name, or empty",{hl}}}]"""


def run(ctx: Ctx) -> int:
    rows = ctx.db.execute("SELECT * FROM sources WHERE status='transcribed' ORDER BY priority DESC, score DESC "
                          "LIMIT 3").fetchall()
    ed = ctx.cfg.get("editing", {})
    lengths = ed.get("lengths", [22, 30, 45, 58])
    max_len, min_len = float(ed.get("max_len", 59)), float(ed.get("min_len", 12))
    max_clips = int(ctx.cfg.get("safety", {}).get("max_clips_per_source", 5))
    llm = LLM(ctx)
    learned = learn.load(ctx)
    n = 0
    for row in rows:
        d = Path(row["local_dir"])
        prof = ctx.cfg["profiles"].get(row["profile"], {})
        try:
            transcript = read_json(d / "transcript.json", {}) or {}
            info = read_json(d / "info.json", {}) or {}
            src = d / "source.mp4"
            dur = row["duration_s"] or ffmpeg.duration(src)
            segs = transcript.get("segments", [])
            combined, _ = compute_signals(src, dur, transcript, info, prof)
            cands = candidates(combined, dur, segs, lengths, max_len, min_len)
            lang = transcript.get("language") or prof.get("language_hint") or "en"
            hindi = lang == "hi"
            personas = [a.get("persona", "") for a in ctx.accounts_for(row["profile"])]
            ranked = llm.json(build_prompt(row, prof, personas, cands, segs, hindi, hooks.prompt_section(ctx))) if cands else None
            by_id = {r.get("id"): r for r in ranked if isinstance(r, dict)} if isinstance(ranked, list) else {}
            rng = seeded(row["video_id"])
            fallback_hooks = prof.get("fallback_hooks") or ["Watch till the end"]
            chosen = []
            for c in cands:
                r = by_id.get(c["id"])
                if by_id and (not r or not r.get("keep")):
                    continue
                r = r or {}
                start = c["start"] + max(0.0, float(r.get("trim_start", 0) or 0))
                end = c["end"] - max(0.0, float(r.get("trim_end", 0) or 0))
                if end - start < min_len:
                    start, end = c["start"], c["end"]
                cand_hooks = [h for h in (r.get("hooks") or []) if isinstance(h, dict)]
                best = hooks.ranked(cand_hooks, ctx)
                hook_style = (best[0].get("pattern") if best else None) or r.get("hook_style") or "reveal"
                if best:
                    r["hook_text"] = best[0]["text"]
                bucket = learn.length_bucket(end - start)
                w = (learn.weight(ctx, "hook_style", hook_style, learned) * learn.weight(ctx, "length_bucket", bucket, learned)
                     * learn.weight(ctx, "source_channel", row["channel_name"], learned))
                llm_score = float(r.get("score", 5) or 5)
                score = (llm_score * 0.6 + c["heur"] * 4) * w if r else c["heur"] * 10 * w
                chosen.append({
                    "start": round(start, 2), "end": round(end, 2), "score": round(score, 3),
                    "hook": (r.get("hook_text") or rng.choice(fallback_hooks)).strip(),
                    "title": (r.get("title") or row["title"] or "")[:90],
                    "why": r.get("why") or "heuristic peak",
                    "features": {"hook_style": hook_style, "heur": round(c["heur"], 3), "llm_score": llm_score if r else None,
                                 "hinglish_lines": r.get("hinglish_lines") or [], "llm": bool(r),
                                 "emphasis": r.get("emphasis") or [], "outro_title": r.get("outro_title") or "",
                                 "hook_candidates": cand_hooks, "hook_pattern": hook_style}})
            chosen.sort(key=lambda x: -x["score"])
            for c in chosen[:max_clips]:
                ctx.db.execute("INSERT INTO clips(source_id,start_s,end_s,score,hook_text,title,reason,lang,features) "
                               "VALUES(?,?,?,?,?,?,?,?,?)",
                               (row["id"], c["start"], c["end"], c["score"], c["hook"], c["title"], c["why"], lang,
                                json.dumps(c["features"], ensure_ascii=False)))
            ctx.db.execute("UPDATE sources SET status='mined', updated_at=datetime('now') WHERE id=?", (row["id"],))
            ctx.db.commit()
            ctx.log.info("mined %s: %d clips (llm=%s)", row["video_id"], min(len(chosen), max_clips), bool(by_id))
            n += 1
        except Exception as e:
            ctx.log.exception("mine %s failed", row["video_id"])
            ctx.db.execute("UPDATE sources SET status='failed', error=? WHERE id=?", (str(e)[:500], row["id"]))
            ctx.db.commit()
    return n
