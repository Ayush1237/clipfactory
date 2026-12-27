# ClipFactory

**by Sky Developers** · free & open source · Instagram [@mashiya.1237](https://instagram.com/mashiya.1237)

📘 **[Download the setup guide (PDF)](setup-guide/ClipFactory-Setup-Guide.pdf)**

Long videos and live streams → finished reels → posted to Instagram and YouTube Shorts, automatically, every day.

ClipFactory runs on your own laptop or PC. An AI watches each video, picks the best moments, edits them into 9:16 reels with animated captions, a hook, zooms, sound effects and creator credit, and posts them at your time slots through the official Instagram and YouTube APIs. You control everything from Telegram on your phone.

## Start here

| You want to... | Open |
|---|---|
| Read the illustrated setup guide (PDF, 9 pages) | **[setup-guide/](setup-guide/)** |
| Set it up yourself (no coding needed, ~1 hour) | **[SETUP_GUIDE.md](SETUP_GUIDE.md)** |
| Hinglish mein setup guide | **[SETUP_GUIDE_HINGLISH.md](SETUP_GUIDE_HINGLISH.md)** |
| Let Antigravity / Claude Code set it up for you: open the folder, type **`/setup`** | **[AI_SETUP.md](AI_SETUP.md)** |
| Make the clips better | [TUNING.md](TUNING.md) |
| Stay safe from copyright strikes | [docs/COMPLIANCE.md](docs/COMPLIANCE.md) |

**Quickest:** download → open the folder in Antigravity or Claude Code → type `/setup`.
**By hand (Windows):** download → double-click `SETUP.bat` → it opens the `GO` wizard → connect your accounts → done.
Mac/Linux: `bash setup.sh`.

## What it does

- **Finds videos** from the creators you're allowed to clip (or any link you send it)
- **AI moment picker** (Gemini, free tier) watches the video and finds hooks, punchlines and reactions
- **Pro edits:** 9:16 layouts (facecam stack, blur fill, crop), word-by-word Hinglish/Hindi/English captions, hook headline, punch zooms, sound effects, colour grade, end card
- **AI reviewer** checks every reel before it posts and re-edits weak ones
- **Smart posting:** up to 10 reels/day per Instagram account at your slots, safe warm-up for new pages, cover frame, hashtags, first comment
- **Live stream clipping:** posts the best moments while the stream is still live
- **Telegram control:** `/status`, `/run <link>`, `/approve on`, `/pause`, morning report
- **Self-healing:** retries failed uploads, cleans the disk, refreshes tokens, `DOCTOR.bat` health check
- **Cloud posting (optional):** reels still go out when the laptop is off

## Main files

| File | What it is |
|---|---|
| `SETUP.bat` / `setup.sh` | one-time install |
| `GO.bat` | account connection wizard (run again any time) |
| `agent_setup.py` | the same setup as single commands, for AI assistants (`status` shows what's left) |
| `run_night.bat` | starts ClipFactory (keep its window open) |
| `DOCTOR.bat` | checks everything and tells you how to fix problems |
| `UPDATE.bat` | gets the newest version (Git installs) |
| `.env`, `secrets/` | your private keys. **Never share them.** |
| `config/config.yaml` | your settings (accounts, posting times, style) |

## For developers / AI agents

Python 3.11+, ffmpeg. `pip install -r requirements.txt && pip install -e .` · CLI: `clipfactory --help` · tests: `python scripts/make_fixture.py && pytest -q`.
Read [AGENTS.md](AGENTS.md) before changing code, and [ARCHITECTURE.md](ARCHITECTURE.md) for the big picture.

---
**Free and open source** under the [MIT License](LICENSE): use it, change it, share it.

Made by **Sky Developers**. Follow **[@mashiya.1237](https://instagram.com/mashiya.1237)** on Instagram for updates. Want a website, automation or tool built? DM us there.
Found a bug or have an idea? Open an [issue](https://github.com/Ayush1237/clipfactory/issues). Pull requests welcome.

**Your responsibility:** only clip videos you have the rights to, and follow Instagram, YouTube and Meta rules ([docs/COMPLIANCE.md](docs/COMPLIANCE.md)).
