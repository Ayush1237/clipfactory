---
description: Fix or tune something in ClipFactory with minimal tokens
---
1. Read AGENTS.md and the top of PROGRESS.md only.
2. Locate code with grep (`grep -rn "<keyword>" src/ | head`). Read only the functions involved.
3. Reproduce with `clipfactory try-render ...` or `clipfactory run -s <stage> --dry-run`.
4. Make the smallest change. Run `pytest -q | tail -5`.
5. Add a dated note to PROGRESS.md (commit only if the user asks). Summarise in 5 lines.
