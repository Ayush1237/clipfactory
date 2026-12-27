---
description: Set up ClipFactory for a new user (install + connect accounts + go live), step by step
---
ClipFactory by Sky Developers. The user is not technical. Talk to them in their own language, one action at a time.

1. Read `AI_SETUP.md` → section "For the AI assistant". Follow its rules strictly (no code changes, never print secrets, never run GO.bat or plain SETUP.bat).
2. If `.venv` does not exist: run `cmd /c .\SETUP.bat /auto` (Mac/Linux: `bash setup.sh --auto`) with a 15-minute timeout and wait for it to finish.
3. Run `.venv\Scripts\python agent_setup.py status`. Start at the first step that is not [OK].
4. Do that step exactly as AI_SETUP.md describes. Every "ASK THE USER" part: send the user the link and the clicks, then wait for their reply.
5. After each step run `agent_setup.py status` again and continue with its `NEXT:` line.
6. Only run `agent_setup.py go-live` after the user says yes.
7. When status shows everything [OK], send the hand-over message (AI_SETUP.md step 9).
