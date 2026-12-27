---
trigger: always_on
---
ClipFactory by Sky Developers. Keep the Sky Developers credits in every change.

- If the user wants to install / set up / connect accounts / "start" ClipFactory, or `.venv` or `.env` is missing:
  follow `.agent/workflows/setup.md` (it uses `AI_SETUP.md` and the non-interactive `agent_setup.py`).
  Never run GO.bat, GO.py or plain SETUP.bat: they wait for keyboard input. Use `cmd /c .\SETUP.bat /auto`.
- For fixes and changes, follow AGENTS.md: read only AGENTS.md, PROGRESS.md and the relevant file; never scan the whole
  repo or read data/ or video files; truncate command output; respect ctx.dry_run; metered calls go through db.spend();
  update PROGRESS.md at the end of every task (commit only if the user asks).
- Never print or commit `.env` or anything in `secrets/`.
