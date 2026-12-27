---
name: clipfactory-editing
description: How ClipFactory writes hooks, edits, reviews and learns (hook engine, edit styles, AI reviewer, strategist). Use when the user asks to improve hooks/titles, change how clips look, copy a reference video's style, tune the reviewer, or make content more viral.
---

# ClipFactory content system

The system works like a small content team. Each role has its own place in the code:

| Role | What it does | Code / config |
|---|---|---|
| **Hook writer** | 5 hook candidates per clip from patterns + the owner's swipe file + our own past winners; picks the best (honesty ≥ 6 required); each account gets a different winner (A/B) | `src/clipfactory/hooks.py`, `config/hooks.yaml`, `config/swipe_hooks.txt`, prompt in `stages/mine.py` |
| **Editor** | Edit styles: layout, captions, headline, zooms, flash, grade, outro | `stages/render.py` (`EDIT_STYLES`), `render/layouts.py`, `render/captions.py`, `render/engine.py`, config `edit_styles:` |
| **Reviewer** | One Gemini vision call per source video reviews all its clips (3 frames each): score, issues, fix (better_hook / switch_style / reject). Re-edits once, then drops | `stages/review.py`, config `review:` |
| **Scheduler** | Best review scores go to the best-performing hours | `stages/schedule.py` |
| **Strategist** | Learns weights from real views (`learn.py`: hook_pattern, edit_style, layout, length, hour, creator…); weekly LLM strategy → `data/strategy.json` (`hook_advice` feeds the next hooks) | `learn.py`, `stages/analytics.py` |

## Token efficiency rules (owner cares a lot)
- Never add a per-render LLM call. Batch per source video (mine = 1 call, review = 1 call). Weekly strategy = 1 call.
- Every LLM call goes through `LLM.json(..., service=..., cap=...)` (daily budgets). Always keep a no-LLM fallback.
- Images for review: small (288px), max 3 per clip.

## Edit style keys (all optional)
`layout` (blur_fill|center_crop|facecam_split|stack_letterbox), `captions` (highlight|reveal), `caption_y`,
`caption_size`, `max_words`, `glow`, `palette` (ASS `&H00BBGGRR`), `punch_zooms`, `flash`, `grade`, `outro`,
`hook` (2.6s hook box), `headline` (hook on screen all clip), `headline_y`.

## Copying a reference video's style
1. Probe: `ffprobe`; cuts `ffmpeg -vf "select='gt(scene,0.25)',showinfo"`; letterbox `cropdetect`; loudness `ebur128`.
   Contact sheet: `ffmpeg -i ref.mp4 -vf "fps=1,scale=240:-2,tile=8x4" -frames:v 1 sheet.jpg`, then look at it.
2. Map each element to a style key. Only code what no key covers (as an optional RenderJob field / build_ass arg).
3. Verify: `clipfactory try-render <video> --start S --end E --style <name>` and inspect extracted frames.
4. `pytest -q` green.

## Improving hooks from a reference
Write the reference's hook into `config/swipe_hooks.txt`. If it's a new *type*, add a pattern to `config/hooks.yaml`
(name, how, examples). Don't hard-code hooks in Python.

## Rules
- One ffmpeg encode per render. Text inside the safe area x 60–1020, y 120–1700.
- No colour emoji in captions (libass). Keep the creator credit. Loudness via measured gain + limiter (−14 LUFS).
- Hooks must be true to the clip (curiosity, not lies). The rights gate stays on.
