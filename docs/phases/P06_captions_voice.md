# P06 — Captions, Hinglish, hook, voice, progress bar (Fast mode, ~60 min)

## Touch
`render/captions.py`, `render/overlays.py`, `services/tts.py`, `render/plan.py` (add overlays), `assets/fonts/`, `tests/test_captions.py`

## Caption language (`profile.caption_lang`: `source | hinglish | hindi | english`)
- Hindi transcript + `hinglish`: use the clip's `hinglish_lines` from P04. If absent, transliterate Devanagari with
  `indic-transliteration` (ITRANS → simple Roman cleanup: drop `.n`/`~`, `aa→a` at word end, lowercase) as a fallback.
  Hinglish lines have segment times but no word times, so split each line into 1–3 word chunks and spread its duration across them proportionally by character count.
- English transcript: use word timestamps directly.
- Mixed: per segment, choose based on script.

## Caption style (ASS file, burned via `subtitles=` filter with `fontsdir=assets/fonts`)
- 1–3 words per chunk, ALL CAPS optional per account, font Montserrat ExtraBold / Poppins Black (download OFL fonts into assets/fonts in this phase)
- Size ~78px, white, black outline 6, shadow 2; active word in the account highlight colour (karaoke `\k` or per-word events)
- Position: centre x, y≈1250 (lower-middle). Keep clear of IG's bottom 20% UI and right action rail (safe box x 60–960)
- Pop-in animation: `\t(0,80,\fscx110\fscy110)\t(80,160,\fscx100\fscy100)`

## Overlays
- **Hook**: first 2.5s, top area y≈260, white text on a rounded semi-opaque box (drawbox + drawtext, or an ASS box style), max 2 lines
- **Credit**: "Credit: <channel_name>" small, top-left, 70% opacity, whole duration (required by COMPLIANCE)
- **Progress bar**: `drawbox=x=0:y=1912:w='iw*t/<dur>':h=8:color=<accent>@0.9:t=fill`
- **End CTA** (last 1.2s, optional per account): "Follow for daily GTA 6 updates" text

## Voice (optional, `voice.enabled` per account or profile)
- `services/tts.py`: edge-tts (`hi-IN-MadhurNeural` / `hi-IN-SwaraNeural` for Hinglish/Hindi, `en-IN-PrabhatNeural` for English)
- Speaks the hook line (or an LLM `voice_line` if present) as an intro over the first 2–3s
- Mix: original audio ducked with `sidechaincompress` (or −12 dB volume during the voice), then loudnorm as before
- If edge-tts fails (it's unofficial), skip the voice, log a warning, and still render
- Optional music bed: random file from `assets/music/` at −24 dB, only if `music.enabled` (off by default)

## Acceptance
- Fixture + fake English transcript: the ASS file has the expected chunk count and timings inside the clip
- Hindi sample → Hinglish chunks are Roman script only
- Render with all overlays exits 0. Save `data/previews/<render_id>.png` at t=1.0s and t=3.0s for human review
