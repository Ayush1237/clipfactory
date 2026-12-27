#!/usr/bin/env bash
# ClipFactory setup for Mac / Linux.   Run:  bash setup.sh
set -e
cd "$(dirname "$0")"
AUTO=""; [ "$1" = "--auto" ] && AUTO=1   # --auto: for AI assistants, never waits for input

echo "== ClipFactory SETUP - by Sky Developers (one time, ~10-15 min) =="

PY=""
for c in python3.12 python3.11 python3.13 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; raise SystemExit(0 if (3,11)<=sys.version_info[:2]<(3,14) else 1)'; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "[!] Python 3.11-3.13 not found."
  echo "    Mac:   brew install python@3.12"
  echo "    Linux: sudo apt install python3.12 python3.12-venv"
  exit 1
fi
echo "[1/5] Python OK ($PY)"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[!] ffmpeg not found.  Mac: brew install ffmpeg   Linux: sudo apt install ffmpeg"
  exit 1
fi
echo "[2/5] ffmpeg OK"

[ -x .venv/bin/python ] || "$PY" -m venv .venv
echo "[3/5] .venv OK"

echo "[4/5] Installing libraries (5-10 min first time)..."
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt -c constraints.txt -q
.venv/bin/python -m pip install -e . -q

[ -f .env ] || cp .env.example .env
mkdir -p secrets
.venv/bin/python -m clipfactory.cli init-db >/dev/null 2>&1 || true
echo "[5/5] Settings file ready (.env). GO step 1 creates config/config.yaml."

echo
echo "SETUP DONE. Next, connect your accounts:   .venv/bin/python GO.py"
if [ -n "$AUTO" ]; then echo "NEXT: .venv/bin/python agent_setup.py status"; exit 0; fi
read -r -p "Start the GO wizard now? [Y/n] " a
case "$a" in [nN]*) exit 0 ;; esac
exec .venv/bin/python GO.py
