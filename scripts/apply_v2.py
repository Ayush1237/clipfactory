"""Apply ClipFactory v2 to this repo (safe to run twice).

  .venv\\Scripts\\python scripts\\apply_v2.py            (Windows)
  python scripts/apply_v2.py --no-selftest

1. hooks v2 into src/clipfactory/pipeline.py (one line, old files untouched otherwise)
2. adds a `v2:` block to config/config.yaml (only if missing)
3. builds the free SFX pack (assets/sfx/)
4. checks the Python packages v2 uses
5. renders 3 demo reels from a test pattern -> data/previews/v2_selftest_*.mp4"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ("\n# ClipFactory v2 (scout + FX editor + synced captions)\n"
        "from .v2 import hooks as _v2  # noqa: E402\n_v2.install(STAGES, PRODUCTION)\n")
BLOCK = """
# ---------------- ClipFactory v2 (all keys optional; defaults in src/clipfactory/v2/defaults.py) -------------
v2:
  enabled: true
  free_tier: true                # FREE Gemini API key (no card): scout uses gemini-3.8/3.6-flash (20 calls/day each),
                                 # judge + spelling use Flash-Lite (500/day). Used-up models wait for the daily reset.
  scout:
    chunk_minutes: 20            # Gemini watches the video in 20-min pieces (pictures + sound)
    max_chunks_per_source: 9     # longer sources: only the hottest pieces (chat speed / loudness / heatmap)
    min_final_score: 7.0         # judge score (1-10) needed to become a reel
    max_clips_per_source: 25
    judge: true                  # Gemini re-watches each candidate: exact in/out + strict score
    chat_replay: true            # past-stream chat speed = highlights marked by the crowd (free)
    series: true                 # story / mission arcs -> PART 1 / 2 / 3
    compilations: true           # good short leftovers -> "Top moments" reel
  captions:
    clip_model: large-v3-turbo   # per-clip transcription = captions locked to the voice (falls back to medium/small)
    max_words: 4
    llm_romanize: true           # Gemini fixes Hinglish spelling word-by-word (timing untouched)
  fx:
    sfx: true                    # whoosh / impact / boom / riser / pop / ding / glitch (made in code, copyright-free)
    shake: true
    slowmo: true
    teaser: true                 # "WAIT FOR IT..." flash-forward of the peak at the start
    dead_air: true
    grades: true                 # colour look per moment type
    music_types: [story, mission, wholesome]   # only if you put royalty-free .mp3 files in assets/music/
  budgets: {gemini_map: 38, gemini_judge: 400, gemini_text: 400}   # Gemini calls per day (free-tier safe)
"""


def step(msg: str) -> None:
    print(f"\n== {msg}")


def main() -> int:
    selftest = "--no-selftest" not in sys.argv
    pipe = ROOT / "src" / "clipfactory" / "pipeline.py"
    if not pipe.exists():
        print("Run this from the ClipFactory repo (src/clipfactory/pipeline.py not found)")
        return 1
    step("pipeline hook")
    txt = pipe.read_text(encoding="utf-8")
    if "_v2.install(" in txt:
        print("already installed")
    else:
        pipe.write_text(txt.rstrip("\n") + "\n" + HOOK, encoding="utf-8")
        print("added to pipeline.py")

    step("config")
    cfgp = ROOT / "config" / "config.yaml"
    if not cfgp.exists():
        print("config/config.yaml missing - copy config.example.yaml first")
        return 1
    ctext = cfgp.read_text(encoding="utf-8")
    import re
    if re.search(r"(?m)^v2:", ctext):
        print("v2 block already present")
    else:
        cfgp.write_text(ctext.rstrip("\n") + "\n" + BLOCK, encoding="utf-8")
        print("v2 block added to config/config.yaml")

    step("packages")
    missing = []
    for mod, pip in (("google.genai", "google-genai"), ("chat_downloader", "chat-downloader"),
                     ("faster_whisper", "faster-whisper"), ("cv2", "opencv-python-headless"), ("numpy", "numpy")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pip)
    if missing:
        print("installing:", " ".join(missing))
        subprocess.call([sys.executable, "-m", "pip", "install", "-q", *missing])
    else:
        print("all present")

    step("SFX pack")
    sys.path.insert(0, str(ROOT / "src"))
    from clipfactory.v2 import sfx
    files = sfx.ensure(ROOT / "assets" / "sfx")
    print(f"{len(files)} sounds in assets/sfx/")

    step("import check")
    import clipfactory.pipeline as p
    assert "scout" in p.PRODUCTION, p.PRODUCTION
    print("stages:", " -> ".join(p.PRODUCTION))

    if selftest:
        step("selftest (3 demo reels, ~2-5 min on a laptop)")
        rc = subprocess.call([sys.executable, "-m", "clipfactory.v2", "selftest"], cwd=ROOT,
                             env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"})
        if rc:
            print("selftest FAILED - send the error above to Claude")
            return rc
    print("\nv2 applied. Restart run_night.bat so the daemon loads it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
