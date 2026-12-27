# P11 — Deploy (Fast mode, ~45 min)

## Touch
`Dockerfile`, `docker-compose.yml`, `deploy/clipfactory.service`, `scripts/backup.sh`, `docs/DEPLOY.md`

## Target machine
Always-on Linux VPS: 4 vCPU / 8 GB RAM / 80+ GB disk is enough for whisper `small` int8 on CPU and ~30 renders/day
(Hetzner CPX31, DigitalOcean, or a home PC that never sleeps). GPU is optional (lets you use `large-v3`).
Set the timezone to Asia/Kolkata.

## Laptop mode (if you run it on your laptop)
- Set `live.max_concurrent: 1`, `transcription.model: small`, `render.workers: 1`, `storage.max_gb: 15`.
- Stop sleep while the daemon runs: Windows `powercfg /change standby-timeout-ac 0` (plugged in), macOS `caffeinate -dims clipfactory daemon`,
  Linux `systemd-inhibit clipfactory daemon`. Auto-start at login: Windows Task Scheduler / macOS launchd plist / systemd user unit (generate all three).
- When the laptop wakes, the scheduler catches up: missed slots within 30 min are posted, older ones are re-planned (no burst posting).

## Docker
- `python:3.11-slim` + `ffmpeg fonts-noto fonts-noto-color-emoji` + requirements; non-root user; `HEALTHCHECK scripts/healthcheck.sh`
- compose: service `clipfactory` runs `clipfactory daemon` (bot runs inside the daemon), `restart: unless-stopped`,
  volumes `./data ./secrets ./config`, `env_file: .env`, log rotation (json-file max-size 10m ×3)
- Alternative without Docker: `deploy/clipfactory.service` systemd unit with `Restart=always`, `WatchdogSec` optional

## Backups
`scripts/backup.sh`: nightly `sqlite3 data/clipfactory.db ".backup data/backup.db"` → upload to R2 `backups/YYYY-MM-DD.db`, keep 14.
Wire it as the 03:30 daemon job too.

## docs/DEPLOY.md
Copy-paste steps: create VPS → install docker → git clone → copy `.env`, `secrets/`, `config/config.yaml` (scp) →
`docker compose up -d` → `/status` on Telegram. Plus how to update: `git pull && docker compose up -d --build`.

## Acceptance
- `docker compose build` succeeds. `docker compose run --rm clipfactory clipfactory run --dry-run` passes
