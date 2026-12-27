# P10 — Telegram control plane, reports, health (Fast mode, ~60 min)

## Touch
`services/telegram.py`, `bot.py` (new), `stages/report.py`, `cli.py` (`bot` command or run inside daemon thread), `tests/test_bot.py`

## Bot (python-telegram-bot v21, polling; only `TELEGRAM_OWNER_CHAT_ID` is allowed, everyone else is ignored)
| command | action |
|---|---|
| /status | counts, next 5 posts, quota/budget left, last errors, heartbeat age |
| /run gta6 | trigger a production tick for that profile now (sets kv flag; daemon picks it up within 1 min) |
| /run <url> [rights] | add-url with rights basis (default asks with buttons: own / permission / campaign) |
| /profiles, /profile on|off <name> | toggle active profiles in `kv` (overrides config) |
| /pause, /resume | publishing pause flag |
| /report | yesterday's report now |
| /approve on|off | approval mode; when on, each qa_passed render is sent as a video with ✅/❌ buttons |
| /skip <post_id> | mark a queued post skipped |
| /logs | last 30 log lines |

## Alerts (rate-limited: max 1 per type per hour)
Stage errors, post failed after retries, quota hit, IG token < 10 days, Google token revoked, disk > 80%, shortage of inventory, heartbeat stale.

## Morning report (08:00 IST)
Posted yesterday per account (x/10), failures, top 3 posts by views with links, new sources mined, inventory (days of runway),
budget usage, scouting suggestions count, anything needing a human. Keep it under 25 lines.

## Health
- Daemon writes the heartbeat. `scripts/healthcheck.sh` exits 1 if older than 20 min (used by Docker healthcheck / systemd watchdog).
- Disk guard: if usage > 80%, run housekeeping early with halved retention.

## Acceptance
- Command handlers unit-tested with a fake Update object
- Live: /status replies, the morning report renders from fixture data
