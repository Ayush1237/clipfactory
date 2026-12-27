# P13 — Live-stream clipping: clip & post while the stream is still live (Planning mode, ~90 min)
Build after P10 (needs render, QA, publish, Telegram).

## Goal
When an allowlisted creator goes live, record the stream in a rolling buffer, detect hype moments in near real time,
and post the clip **within 10–15 minutes of the moment, while the stream is still running**. Same rights gate as uploads.

## Touch
`stages/live.py`, `live/{watcher.py,recorder.py,detector.py,cutter.py}`, `cli.py` (live job + `clipfactory live <url>`),
`bot.py` (`/live <url>`, `/live stop`), `stages/schedule.py` (live lane), `tests/test_live.py`

## 1. Watcher (every 2 min, its own executor so it never waits on renders)
- For each allowlisted channel with `live: true` in the profile: check `https://www.youtube.com/channel/<id>/live`
  with yt-dlp `extract_info(download=False)`. Check `is_live`. **No API quota used.** Check each channel at most every 5 min, with jitter.
- Manual: `/live <url>` or `clipfactory live <url> --profile gta6 --rights campaign`.
- On live: create a `sources` row (`platform='youtube_live'`, status `approved` if rights pass) and start a recorder.
- Max concurrent recordings: `live.max_concurrent` (default 2; laptops: 1).

## 2. Recorder (rolling buffer)
- `yt-dlp -f "best[height<=1080]" -o - <url> | ffmpeg -i - -c copy -f segment -segment_time 30 -reset_timestamps 1 data/live/<vid>/seg_%06d.ts`
  plus a segment index (start wall-clock time per segment).
- **Ring buffer**: delete segments older than `live.buffer_minutes` (default 20) unless a pending clip references them.
- Restart the pipe on error (manifests expire). Stop when the stream ends, then delete every leftover segment within 10 min.

## 3. Detector (runs every 30s per stream, cheap signals only)
- **Chat velocity** (strongest signal for live): `chat-downloader` live chat → messages/10s; z-score vs the last 10 min.
  Bonus for reaction tokens (😂, LOL, W, OMG, "clip it", "?!!").
- **Loudness** z-score on the newest segments (ffmpeg ebur128).
- **Keyword hits**: transcribe ONLY the last 60s when chat or loudness spikes (whisper `base`/`small` int8, fast).
- Trigger when combined score > `live.trigger_threshold` and ≥ `live.min_gap_min` since the last clip from this stream.

## 4. Cutter → fast render → live lane
- Window: from 20s before the spike to 15–25s after (wait for those segments), snapped to the transcript sentence end if available.
- Concat segments (`-c copy`) → normal render path with `fast=True`: preset `ultrafast`, no voice, captions on, hook text from
  `live.hooks` or ONE small LLM call (only if `live.llm_hooks` and budget allows). Caption prefix "🔴 LIVE NOW".
- QA (quick checks only) → **live lane**: a post row with `scheduled_at=now` that bypasses slots.
  Caps: `live.max_posts_per_stream_per_account` (3), ≥ 20 min between live posts on the same account. Live posts count toward the daily target (the scheduler drops the latest remaining slots).
- Caption includes "Watch live: <stream url>" (drives traffic to the creator, which campaigns like).
- Telegram: "🔴 Clipped <channel> live → posted <permalink> (moment→post 9m)".

## 5. Latency budget (target ≤ 15 min)
Detection ≤ 1 min, wait for tail segments ~0.5 min, cut+render ≤ 4 min (ultrafast, 1080p), upload+IG processing 2–6 min.
Log `latency_s` per live post in `renders.variant` and show the median in the morning report.

## Acceptance
- Unit tests: ring buffer deletion keeps referenced segments; detector fires on a synthetic chat spike; live lane respects caps
- Simulation: feed `tests/fixtures/sample_16x9.mp4` as a fake live (ffmpeg `-re` into the segmenter) → ≥1 clip rendered in dry run, segments cleaned after "end"
