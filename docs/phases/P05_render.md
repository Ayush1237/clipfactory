# P05 — Renderer (Planning mode, ~75 min)

## Touch
`stages/render.py`, `render/plan.py` (new: RenderPlan + filtergraph builder), `render/layouts.py`, `tests/test_render.py`

## Design: one encode per output
Build a `RenderPlan` dataclass (input, start, end, layout, zoom, overlays[], audio_mix[], out).
P05 builds the video layout and audio. P06 adds overlays to the same plan. `render/plan.py: to_ffmpeg_args(plan)` produces ONE ffmpeg command.

## Variants
For each `proposed` clip, for each account whose `profiles` include the clip's profile, create a `renders` row (`pending`), then render.
Variant is seeded by `hash(account_id, clip_id)`. Store the chosen values in `renders.variant` JSON:
- layout (auto, see below), zoom 1.00–1.08, caption colour from account palette, hook style text variant
- read `data/learned.json` for preferred layout if present (20% exploration)

## Layouts (output 1080x1920, 30fps)
- **blur_fill** (default): bg = source scaled to cover 1080x1920, boxblur=20:2, darkened eq=brightness=-0.1;
  fg = source scaled to width 1080 (×zoom), centred slightly above the middle (y≈ 560).
- **center_crop**: crop 9:16 from centre (only for talking-head sources).
- **facecam_split**: detect a facecam by sampling 8 frames with mediapipe face detection. If a face box is consistently
  inside one corner quadrant: top 40% = facecam crop scaled, bottom 60% = gameplay crop/zoom. If mediapipe isn't
  installed, skip this layout.
- `auto`: facecam_split if detected, center_crop if the face covers >8% of the frame centre, else blur_fill. Profile can force one.

## Encoding
`-ss <start> -to <end>` placed after `-i` for accuracy (or before with re-encode; benchmark on fixture and pick).
`libx264 -preset veryfast -crf 20 -pix_fmt yuv420p -profile:v high -movflags +faststart`, AAC 128k 44.1k,
audio `loudnorm=I=-14:TP=-1.5:LRA=11`. Fade in 0.15s / out 0.3s.
Output `data/renders/<clip_id>_<account_id>.mp4`. Then render `rendered`, and the clip becomes `rendered` when all its variants are done.
Concurrency: `render.workers` (default 1 on small VPS).

## Acceptance
- Fixture renders: 1080x1920, duration within ±0.15s, integrated loudness −14±1 LUFS (check via ebur128)
- facecam fixture picks `facecam_split` (if mediapipe available)
- Two accounts produce two different files (different hash)
