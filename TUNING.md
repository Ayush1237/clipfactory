# Tuning guide

Everything below is in `config/config.yaml` or `config/profiles/*.yaml`. Restart the daemon after edits.
Use `clipfactory try-render <video> --start S --end E --account ig_main` to see a change in 1 minute.

## Clip quality
| Want | Change |
|---|---|
| Shorter / longer clips | `editing.lengths` (e.g. `[18, 25, 35]` for fast-paced gaming) |
| Better moment picking | profile `moment_hints` + `moment_hints_keywords` (words that appear in good moments) |
| More/less clips per video | `safety.max_clips_per_source` |
| Better hooks/titles | account `persona` + profile `description` (fed to the LLM), `fallback_hooks` |
| Gameplay with streamer cam | `layout: auto` detects the facecam; force with `layout: facecam_split` |
| Talking-head shows (IGL) | `layout: center_crop` |
| Sharper video | `render.preset: medium`, `render.crf: 18` (slower) |
| Weak laptop | `render.preset: ultrafast`, `transcription.model: small`, `live.max_concurrent: 1` |

## Edit style (the "look")
- `edit_style: reaction_pro` on an account = the streamer-reaction look: black bars, cam on top / gameplay below,
  captions on the seam that build word by word with colour-popped keywords + glow, punch-in zooms and a flash on the
  loudest reactions, punchy grade, outro title card. `clean` = simple full-frame with highlighted captions.
- Compare quickly: `clipfactory try-render video.mp4 --start 60 --end 90 --style reaction_pro` (and `--style clean`).
- Tweak or create styles under `edit_styles:` in config (e.g. copy reaction_pro to `reaction_soft` with
  `punch_zooms: 0`, `flash: false`) and give each account a different one, which also keeps your two IG accounts from looking identical.

## Hooks (the most important lever)
- **Patterns**: `config/hooks.yaml` (warning, gatekeep, person_reaction, secret, question, POV, …). Add your own.
- **Swipe file**: `config/swipe_hooks.txt`, or Telegram `/hooks add Don't steal this car`. Paste hooks you love while
  scrolling; the AI copies their style, not their words. `/hooks` shows the list + your best performers.
- Every clip gets 5 hook candidates (same AI call). Each account gets a different winner (A/B test), and analytics
  learns which *pattern* wins on your pages. Misleading hooks (honesty < 6) are never used.
- `headline: true` in an edit style keeps the hook on screen for the whole clip (top bar).

## AI reviewer / editor
- `review.min_score` (default 6/10): below it a clip is re-edited once (better hook or other style), then dropped.
  Raise it for quality (fewer posts), lower it for quantity.
- One call reviews all clips of a source video. `review.max_calls_per_day` caps cost.
- Higher-scored clips get your best-performing hours. The morning report shows the average score; the Sunday strategy
  says whether the reviewer's scores matched real views (and its hook advice feeds the next week's hooks).

## Captions
| Want | Change |
|---|---|
| Hinglish / Hindi / English / as spoken | account `caption_lang: hinglish / hindi / english / source` |
| Font | put a .ttf in `assets/fonts/`, set `captions.font` to its family name |
| Hindi (Devanagari) captions | add `NotoSansDevanagari-Bold.ttf` to assets/fonts and `captions.font: Noto Sans Devanagari` |
| Position / size | `captions.y` (default 1250 of 1920), `captions.size` |
| Highlight colour | account `highlight_color` (`&H00BBGGRR`, e.g. yellow `&H0000E5FF`, green `&H0066FF33`) |
| AI voice intro | account `voice: true` (Hinglish voice reads the hook, original audio ducks) |
| Natural Hinglish | set `GEMINI_API_KEY`. Without it, Hindi is transliterated word-by-word (rougher) |

## Posting
| Want | Change |
|---|---|
| Times | account `slots` (IST). Analytics shows the best hours in the weekly report |
| Volume | account `daily_target` (YouTube: stay ≤ 6 until the quota increase) |
| Less repetition from one video | `schedule.max_per_source_per_day`, `min_hours_between_same_source` |
| Captions/hashtags | profile `caption_templates`, `hashtags.core` / `hashtags.pool` |
| First comment | `branding.first_comments` |

## Sources
| Want | Change |
|---|---|
| Which creators | profile `allowed_channels` (with `rights_basis` + `proof`); `live: true` to clip their streams |
| How fresh / big | profile `discovery.published_within_hours`, `min_views`, `max_new_sources_per_day` |
| New creator ideas | read `data/reports/scouting-*.md` (daily) |
| New topic | copy `config/profiles/gta6.yaml` → `my_topic.yaml`, then `/profile on my_topic` |

## Live clipping
`live.trigger_threshold` (lower = more clips), `live.min_gap_min`, `live.max_posts_per_stream_per_account`, `live.hooks`.

## Storage
`storage.max_gb` (hard cap), `storage.min_free_gb` (emergency cleanup). Raw videos are deleted as soon as they're clipped.

## The learning loop does some tuning for you
After about a week of posts, `data/learned.json` shifts weight toward the layouts, hook styles, lengths, creators
and hours that perform best on *your* accounts (20% of choices still explore). Read the Sunday report.
