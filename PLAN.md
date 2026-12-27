# ClipFactory: Master Plan

> **Update:** all phases are now implemented in code (see PROGRESS.md). The phase table below and `docs/phases/` are kept as the design spec / reference for tuning and extending.

## 1. Goal
A hands-off production system:
- **Input**: a pasted URL (`/run <url>`) OR automatic discovery of the fastest-growing
  recent videos from approved creators for a topic profile (gta6, funny_clips, …).
- **Output**: ≥10 reels/day on IG account A, ≥10 on IG account B, 10 Shorts/day on YouTube,
  plus a daily CSV for clipping-campaign submissions.
- **Loop**: analytics pulled daily and used to adjust what gets clipped, how it is edited,
  and when it is posted.
- **Human time**: ~2 min/day reading the Telegram morning report.

## 2. Two separate budgets (important)
| | Build time (Antigravity) | Run time (production) |
|---|---|---|
| What uses it | Agents writing code | The daemon on your server |
| Model | Antigravity Gemini (your 4 accounts) | Gemini API key (AI Studio), Flash model |
| Limit | 5h windows + weekly cap | per-day call cap in `config.yaml` (`llm.daily_call_cap`) |

The production system must **never** need Antigravity to run. Otherwise it stops when
your limits run out at 3 AM.

### Build-token strategy
- 13 phases. Each fits in **one** session (~30–90 min agent time) with its own spec file.
- Agents read only `AGENTS.md`, `PROGRESS.md` and the current phase file. No repo-wide scans.
- Contracts (DB schema, `Ctx`, stage signature) are already written, so agents don't redesign.
- Tests use a 10-second generated fixture video, not real downloads (fast and cheap).
- Planning mode only for P04, P05, P08. Fast mode for everything else.
- Every phase ends with a `PROGRESS.md` handoff + git commit, so switching accounts mid-build costs ~2k tokens.
- Estimated total: ~10–14 agent-hours, so 1–2 days across your accounts, including fixes.

### Run-token strategy
- **1 LLM call per source video** (moment ranking + hooks + titles + Hinglish lines, batched).
- Transcription is local (faster-whisper) and free.
- Weekly insight summary is 1 call.
- About 8 sources/day ≈ 10–20 calls/day, which fits the free/cheap Flash tier.

## 3. Phases
| # | Phase | Mode | Needs keys? |
|---|---|---|---|
| P00 | Bootstrap, env check, fixture | Fast | no |
| P01 | Core: config, DB, logging, budget, CLI | Fast | no |
| P02 | Sources: manual URL, discovery, rights gate | Fast | YT API key (optional) |
| P03 | Download + transcribe | Fast | no |
| P04 | Moment finder (signals + 1 LLM rerank) | Planning | Gemini key (optional, has fallback) |
| P05 | Renderer: cut, 9:16 layouts, loudness | Planning | no |
| P06 | Captions, Hinglish, hook, voice, progress bar | Fast | no |
| P07 | QA + metadata | Fast | no |
| P08 | Storage, scheduler, IG + YT publishers | Planning | yes |
| P09 | Analytics + learning loop | Fast | yes |
| P10 | Telegram control plane + reports + health | Fast | Telegram token |
| P13 | **Live-stream clipping** (clip + post while the stream is live) | Planning | yes |
| P14 | **Covers/thumbnails, descriptions, first comment, playlists, banner** | Fast | yes |
| P11 | Docker + deploy + backups | Fast | VPS |
| P12 | 48h soak test, then go live | — | all |

Build order: P00→P10, then P13, P14, then P11, P12. P05 and P06 can swap. P10 can be built any time after P01.

## 4. Pipeline (each stage is idempotent and resumable)
discover → rights → download → transcribe → mine → render → qa → schedule → publish → analytics
Each stage picks rows in status X and moves them to Y. A crash just means the next tick continues.

## 5. Extras I added beyond the request
1. **Rights gate**: only clips approved creators / campaigns / your own uploads. This keeps accounts alive (see docs/COMPLIANCE.md).
2. **Outlier score**: "best growing" = views/hour **and** views vs. that channel's normal, not just raw views.
3. **YouTube "Most replayed" heatmap** as a free top signal for moments.
4. **Per-account variants**: account A and B never get byte-identical videos (different hook, caption colour, zoom, order) to avoid duplicate-content suppression.
5. **Facecam-aware layout**: auto split-screen when a streamer cam is detected, otherwise blur-fill.
6. **Hook text first 2.5s + progress bar + creator credit + loudness −14 LUFS**.
7. **Optional Hinglish AI voice intro** (edge-tts, free), with original audio ducked underneath.
8. **Auto QA**: black frames, freezes, silence, duration, loudness. Bad renders never post.
9. **Approval mode** for week 1: renders arrive on Telegram with ✅/❌ before scheduling.
10. **Learning loop**: Thompson sampling over layout, hook style, length, and post hour, using 48h performance.
11. **Creator scouting report**: discovery suggests new high-growth creators for you to approve.
12. **Quota guard**: tracks YouTube API units, IG publish limit, and LLM calls. Defers instead of failing.
13. **Token-expiry watchdog**: warns before IG tokens (60 days) or Google OAuth break.
14. **Campaign CSV**: daily list of posted URLs per creator, for clipping-campaign payouts.
15. **Storage cleaner (hourly)**: raw videos deleted as soon as they're clipped, renders deleted once posted,
    temp/audio/failed files wiped, a hard GB cap plus an emergency cleanup when the laptop disk is low. It only ever touches `data/`.
17. **Live mode**: watches allowlisted creators' streams (no API quota), records a 20-min rolling buffer, detects hype from
    chat speed + loudness, and posts the clip in ≤15 min while the stream is still live.
18. **Covers & branding**: auto cover/thumbnail per post (best frame + hook text), auto first comment, auto playlists,
    weekly YouTube banner + channel description refresh. Instagram bio/profile pic changes come as suggestions only, since the API doesn't allow them.
16. **Nightly DB backup** to object storage.

## 6. Known hard limits (verify current numbers in the official docs)
- **YouTube upload quota**: `videos.insert` costs about 1,600 of the default 10,000 units per day,
  which is about 6 uploads/day per Google Cloud project. For 10/day, apply for a quota increase (P08 notes).
  Unaudited API projects may upload as **private only** until you pass the audit form.
- **Instagram**: publishing only for Professional accounts through the official API, with a 24h per-account cap
  (well above 10). The video must be at a public URL, so object storage is needed.
- **Google OAuth "Testing" mode**: refresh tokens expire every 7 days. Set the consent screen to "In production".
- The machine must be **always on**. A sleeping laptop means nothing posts.

## 7. Definition of done
- `clipfactory daemon` runs for 48h unattended in live mode.
- ≥10 posts/day/account land at the configured slots, with zero duplicate posts.
- Morning report arrives. Analytics rows exist for posts older than 24h.
- Killing the process mid-render and restarting causes no duplicates and no lost items.
