# Rules for AI agents (Antigravity) working on this repo

> **Production release (v4).** Do NOT rewrite or "re-implement" existing modules. Updates come from the
> GitHub repo (`UPDATE.bat` = `git pull` + reinstall). To diagnose anything run `python -m clipfactory.cli doctor`
> (or Telegram /health, /errors). Self-heal (`stages/selfheal.py`) already retries network/IG/render failures;
> `/retry` requeues failed posts. v2 editor/scout lives in `src/clipfactory/v2/` (see docs/V2.md).
> **First-time setup for a new user? Follow `AI_SETUP.md`, not this file.**

ClipFactory is made by **Sky Developers**: keep that credit (LICENSE, README, banners) in every change.

The system is fully implemented. Your job is to **tune, fix, or extend** what the human asks, using as few tokens as possible.

## Start of session
1. Read this file and `PROGRESS.md` (latest notes). Read `ARCHITECTURE.md` only if you need the big picture.
2. Find the code with `grep -rn "<keyword>" src/ | head`. Don't read whole directories.
3. Each stage is one file in `src/clipfactory/stages/`, and its detailed spec is in `docs/phases/`.

## Token discipline
- Never read `data/`, `.venv/`, or video files. Truncate output (`| tail -40`).
- Reproduce bugs with `clipfactory try-render` or `clipfactory run -s <stage> --dry-run`, not with full runs.
- Tests: `pytest -q` (~20s). Media tests use `tests/fixtures` (make with `python scripts/make_fixture.py`).

## Don't break
- DB schema in `db.py`: only ADD columns/tables. Stage signature `run(ctx) -> int`. Status names in `models.py`.
- Every external side effect respects `ctx.dry_run`. Every metered API call goes through `db.spend()`.
- The rights gate (`stages/rights.py`) and `safety.require_rights_basis` stay on.
- Housekeeping may only delete inside `data/` (`util.is_inside`).
- Posting only via official APIs (no browser automation for IG/YouTube).

## End of session
`pytest -q` green → add a short dated note to PROGRESS.md (what changed, why). Commit only if the user asks: local commits can block `UPDATE.bat` (`git pull --ff-only`).
