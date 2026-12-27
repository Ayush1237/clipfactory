# Progress

## v3.1.0 cloud posting (2026-11-21)
- stages/prestage.py + services/cronjob.py: upload next 22 h of reels ahead, cron-job.org timers publish at slots
  while the laptop is off; reconcile on return; /pause cancels timers. Tests: tests/test_cloud_publish.py (51 total).

## v3.0.0 production release (2026-11-21)
- v2 quality engine: Gemini scout (watches video) + judge, product lines (fight/funny/story series/compilations),
  FX pack (SFX, grades, shake, slow-mo, teaser, glitch), per-clip synced captions, FREE Gemini tier routing.
- v3 hardening: self-heal stage, network-aware publish, IG preflight + safe re-encode, doctor (/health),
  single-instance daemon, UTF-8 everywhere, weekly yt-dlp update, approvals re-sent, UPDATE.bat with rollback.
- Verified here: 46 tests; simulated night (scout -> render -> QA -> schedule -> internet drop -> IG rejection
  -> re-encode -> posted); installer on an old install (keeps config/profiles/.env/secrets/db) + rollback on
  broken code. NOT verifiable here: real Gemini/IG/YouTube calls and the caption model download (do on laptop).

## Status: all stages implemented (2026-11-20)
| Part | Code | Verified here |
|---|---|---|
| Discover (allowlist + velocity/outlier scoring + scouting) | stages/discover.py | unit test (scoring); live API untested |
| Rights gate | stages/rights.py | unit test |
| Download (yt-dlp / local file) | stages/download.py | local file ✅ |
| Transcribe (faster-whisper, hot windows for long videos) | stages/transcribe.py | runs without whisper (fallback); install whisper locally |
| Moment finder (heatmap, loudness, speech, keywords, scenes + 1 LLM call) | stages/mine.py | heuristics ✅, LLM path untested (needs key) |
| Render (layouts, captions, Hinglish, hook, credit, voice, music, progress bar, covers) | stages/render.py, render/ | ✅ real renders, 1080x1920, −14 LUFS |
| QA + metadata + approval mode | stages/qa.py, metadata.py | ✅ |
| Scheduler (slots, jitter, spacing, cross-account gap) | stages/schedule.py | ✅ unit test |
| Publish IG/YT + covers + first comment + playlists + retries | stages/publish.py, services/ | dry run ✅; real APIs untested (needs keys) |
| Analytics + learning loop + weekly insight | stages/analytics.py, learn.py | learning ✅ unit test; API pulls untested |
| Telegram bot + morning report | bot.py, stages/report.py | report ✅; bot untested (needs token) |
| Storage cleaner, token refresh, backups | stages/housekeeping.py | ✅ (safety test: never deletes outside data/) |
| Live clipping (rolling buffer, chat+loudness spikes, post while live) | stages/live.py | detect+cut+render+queue ✅ on simulated stream; real stream untested |
| Branding (banner, channel text, description refresh) | stages/branding.py | banner image ✅; upload untested |
| Deploy (Docker, systemd, Windows/Mac scripts) | Dockerfile, deploy/ | not run here |

## First things to verify on your machine (expect small fixes, since APIs change)
1. `pytest -q` passes
2. `try-render` on a real GTA 6 video looks good; tweak captions/layout (TUNING.md)
3. One manual `/run <url>` with whisper + Gemini key → check Hinglish captions and hooks
4. One real post per platform with `/approve on`
5. A real live stream with `/live <url>`

## Notes (newest first)
- 2026-12-27: public release prep (v4.1.1): one-click SETUP.bat / setup.sh, GO step 1 asks how many IG pages / YouTube / time zone, optional Task Scheduler auto-start in step 7, `GO.py --status` and `--step N` for AI assistants, no hard-coded C:\clipfactory paths, SETUP_GUIDE (+Hinglish), AI_SETUP.md, constraints.txt with known-good binary versions, LICENSE.
- 2026-11-20: content team update: hook engine (patterns, swipe file, 5 candidates, per-account A/B, on-screen headline), AI reviewer/editor stage (1 vision call per source), strategist (strategy.json hook advice, learns hook_pattern/edit_style/post hour), Telegram /hooks /strategy. 23 tests passing.
- 2026-11-20: added `reaction_pro` edit style (stack_letterbox layout, reveal captions with keyword colour + glow, punch zooms, flash, grade, outro card) based on the user's reference reel; `try-render --style`. 19 tests passing.
- 2026-11-20: initial implementation + tests (18 passing).
