# P03 — Download + transcribe (Fast mode, ~45 min)

## Touch
`stages/download.py`, `stages/transcribe.py`, `services/ffmpeg.py` (new), `tests/test_media.py`

## Download (`approved → downloaded`)
- Order: `priority DESC, score DESC`. Max `download.max_per_run` per tick.
- yt-dlp options: `format: "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b"`, `merge_output_format: mp4`,
  `outtmpl: data/sources/<video_id>/source.%(ext)s`, `writeinfojson: True`, retries 3, optional `cookiefile` from config.
- Save `info.json`. It contains `heatmap` (most replayed), `chapters`, `channel`, `duration`. P04 uses these.
- Fill missing metadata on the source row. Set `local_dir`.
- Failure means `failed` + error. Retry up to 2 times on later ticks (attempt count kept in kv `dl_attempts:<id>`).

## Transcribe (`downloaded → transcribed`)
- Extract audio: `ffmpeg -i source.mp4 -vn -ac 1 -ar 16000 audio.wav`.
- Engine from config:
  - `faster-whisper` (default): model `transcription.model` (small/medium on CPU with `compute_type=int8`, large-v3 on GPU),
    `word_timestamps=True, vad_filter=True`, `language=profile.language_hint or None`.
  - `gemini` (optional, faster on weak servers): upload audio, ask for JSON segments with word times. Counts against LLM budget.
- Long sources (> `transcription.max_full_minutes`): transcribe only windows around the top 8 heatmap/loudness peaks (±90s). Saves hours of CPU.
- Write `transcript.json`:
  `{language, duration, segments:[{start,end,text,words:[{w,s,e,p}]}]}` (Hindi stays Devanagari here).

## services/ffmpeg.py helpers (reused later)
`probe(path)->dict`, `run(args)`, `loudness_series(path, step=0.5)->list[(t,lufs)]` (ebur128 momentary),
`scene_times(path, thr=0.3)`, `extract_frame(path, t, out)`.

## Acceptance
- Fixture: `loudness_series` finds peaks near 3s and 7s
- `speech_en.mp3` / `speech_hi.mp3` (if present) transcribe with the correct language and non-empty words
- End-to-end on fixture inserted as a manual source (use a `file://` path, so support local files in download)
