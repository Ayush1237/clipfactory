# P00 — Bootstrap (Fast mode, ~20 min)

## Goal
The repo installs, the DB initialises, the smoke test passes, and a fixture video exists.

## Touch
`pyproject.toml`, `requirements.txt`, `scripts/make_fixture.py`, `.gitignore`

## Steps
1. Check: `python3 --version` (≥3.11), `ffmpeg -version | head -1`, `ffprobe -version | head -1`.
   If ffmpeg is missing, tell the human the install command for their OS and stop.
2. `python3 -m venv .venv && . .venv/bin/activate && pip install -e . -r requirements.txt 2>&1 | tail -5`
   (Windows: `.venv\Scripts\activate`). If `faster-whisper` or `mediapipe` fails, note it in PROGRESS and continue. They are needed in P03/P05.
3. `cp config/config.example.yaml config/config.yaml` and `cp .env.example .env` (only if missing).
4. `git init` (if needed), make sure `.gitignore` covers `data/ .env secrets/ .venv/ config/config.yaml`.
5. `python scripts/make_fixture.py` creates:
   - `tests/fixtures/sample_16x9.mp4`: 10s 1920x1080 testsrc2 + 440Hz tone with 2 loud bursts at 3s and 7s
   - `tests/fixtures/sample_facecam.mp4`: same, plus a bright 400x300 box in the bottom-right corner (fake facecam)
   - If `edge-tts` is installed: `tests/fixtures/speech_hi.mp3` and `speech_en.mp3` (one short sentence each) for P03
6. `clipfactory init-db && clipfactory run --dry-run && clipfactory status`

## Acceptance
- `pytest -q` is green
- `clipfactory run --dry-run` exits 0 and every stage reports `not_built` or `ok`
- Fixtures exist and `ffprobe` shows 1920x1080, 10s
