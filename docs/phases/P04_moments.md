# P04 — Moment finder (Planning mode, ~75 min)

## Touch
`stages/mine.py`, `services/llm.py` (new), `tests/test_mine.py`

## Signals (all free, normalised 0–1 over the video)
1. **heatmap** from info.json (YouTube "most replayed"). Weight 0.35 (redistribute to the others if absent).
2. **loudness z-score** peaks (crowd laughs, shouting, explosions). 0.20
3. **speech energy**: words/sec + exclamations/questions in the transcript. 0.15
4. **keyword hits** from `profile.moment_hints_keywords` (e.g. "trailer", "leak", "map", "Vice City"; for IGL "roast", laughter). 0.15
5. **scene-change density** (gameplay action). 0.15
6. Boost ×1.2 near chapter starts whose titles match keywords.

## Candidates
- Window lengths from `editing.lengths` (default 22, 30, 45, 58 s).
- **Start**: snap to the beginning of the sentence that starts ≤3s before the local peak (hook first). Never start mid-word.
- **End**: snap to the sentence end after `start+len`. Hard cap at `editing.max_len`.
- Score = mean signal in window + 0.5×max signal. NMS: drop overlaps >30%. Keep the top 12.

## LLM rerank — exactly ONE call per source
`services/llm.py`: google-genai client, model `llm.model_fast`, `response_mime_type="application/json"` with a response schema,
temperature 0.4, retry once on invalid JSON, `db.spend(ctx.db,"llm",1,cap)`.
Prompt input (keep it under ~6k tokens): video title, channel, profile description + hints, account personas,
and the 12 candidates as `{id, start, end, text (≤600 chars)}`.
Output per candidate:
```json
{"id":3,"keep":true,"score":8,"hook_style":"question|shock|reveal|funny|opinion",
 "hook_text":"≤7 words, profile caption language",
 "title":"≤60 chars, no false claims","why":"one line",
 "trim_start":0.0,"trim_end":0.0,
 "hinglish_lines":[{"s":12.3,"e":14.1,"text":"..."}]   // only if transcript is Hindi
}
```
(`hinglish_lines` = natural Roman-Hindi rewrite of each transcript segment inside the window, timed to segment times. P06 uses it.)
- Keep `keep==true`, sort by `score*0.6 + heuristic*4`, take `safety.max_clips_per_source`.
- Store clips with `features` JSON (signals, hook_style, length bucket, llm score, hinglish_lines).
- **No key or budget exhausted**: heuristic top N, `hook_text` from profile `fallback_hooks` (rotate), no Hinglish lines (P06 falls back to transliteration).
- Read `data/learned.json` if present: multiply candidate scores by the learned weight of their length bucket/hook style (P09 writes it).

## Acceptance
- Fixture: heuristic-only mode yields ≥1 clip around 3s or 7s
- LLM parse tested with canned JSON (incl. one malformed response → retry → fallback)
- Live check (if `GEMINI_API_KEY`): one real source → clips listed in `clipfactory status`
