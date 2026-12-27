#!/bin/sh
# macOS: keeps the Mac awake while the daemon runs and restarts it if it crashes.
cd "$(dirname "$0")/.." && . .venv/bin/activate
while true; do
  caffeinate -dims clipfactory daemon
  echo "daemon stopped, restarting in 20s"; sleep 20
done
