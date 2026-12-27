# P01 — Core hardening (Fast mode, ~40 min)

The skeleton already exists. Complete and test it. Don't redesign it.

## Touch
`src/clipfactory/{config.py,db.py,log.py,cli.py,pipeline.py}`, `tests/test_core.py`

## Spec
1. **Config validation** (pydantic v2): validate `config.yaml` top-level keys, accounts
   (id, platform in {instagram, youtube}, profiles, slots `HH:MM`, daily_target) and profiles.
   On error, print a friendly message naming the bad key. `load_config()` returns a plain dict (keep compatibility).
2. **Migrations**: `db.MIGRATIONS` list of SQL strings, applied in order. Track the version in `kv('schema_version')`.
3. **Budget**: `db.spend()` exists. Add `db.remaining(db, service, cap)`.
   Note: YouTube quota resets at midnight **Pacific**, so the `youtube` budget day uses America/Los_Angeles. Every other service uses config timezone.
4. **Locks**: `pipeline.run_stages` takes a file lock (`data/locks/<group>.lock`, use `filelock`) so two daemons or a manual run can't overlap.
5. **status** command: table of counts per status for sources, clips, renders, posts. Next 5 scheduled posts. Today's budget usage. Last error per stage (rich table).
6. **Heartbeat**: the runner writes the ISO time to `data/heartbeat` after each group.
7. **Storage cleaner** `housekeeping.run(ctx)` (runs **hourly**, plus immediately when free disk < `storage.min_free_gb`).
   Goal: the system never eats your laptop's disk. Rules (all configurable under `storage:`):
   - **Raw source video** (`source.mp4`) deleted as soon as all its clips are rendered (`delete_source_after_render`), or after
     `source_max_hours` (default 24h) no matter what. Keep only `info.json` + `transcript.json` (KBs).
   - `audio.wav` deleted right after transcription. yt-dlp `.part`/`.ytdl`/temp files older than 2h deleted.
   - **Renders** deleted once posted on their platform (the file lives in R2 / on IG/YT now): `render_keep_hours_after_post` (default 0).
     Unposted renders older than `unposted_render_max_days` (3) deleted (stale trends).
   - Rejected / failed / qa_failed artifacts: deleted after 24h. Previews (PNG) after 7 days. R2 objects 3 days after posting.
   - Live segments: ring buffer (P13) + full wipe 10 min after a stream ends.
   - Logs: rotation (already set). DB: `VACUUM` weekly. Reports older than 60 days zipped.
   - **Hard cap**: if `data/` > `storage.max_gb`, delete in order: oldest unposted renders → previews → transcripts of mined sources older than 7d.
   - **Safety**: only deletes paths that resolve inside `data/`. Never follows symlinks. Never touches anything else on the laptop.
     In dry_run it deletes local files anyway (they're ours) but never remote R2 objects.
   - Logs "freed X GB" and stores it in kv for the morning report ("🧹 Freed 6.2 GB, data/ now 3.1 GB, disk free 84 GB").

## Acceptance
- `pytest -q tests/test_core.py`: config error message, migration idempotency, spend cap, lock prevents concurrent run
- `clipfactory status` prints tables on an empty DB
