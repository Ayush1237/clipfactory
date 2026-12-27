# P08 — Storage, scheduler, publishers (Planning mode, ~90 min)

## Touch
`stages/schedule.py`, `stages/publish.py`, `services/{storage,instagram,youtube}.py`, `scripts/yt_oauth.py`, `scripts/ig_token.py`, `tests/test_publish.py`

## Scheduler (`qa_passed → scheduled`, creates `posts` rows)
Runs every production tick, and plans **today + tomorrow** (IST):
- Per account: free slots = `account.slots` not yet taken today, each with deterministic jitter ±`schedule.jitter_min` (seeded by date+account).
- Fill with that account's `qa_passed` renders, ordered by `clip.score` and freshness (sources < 48h first, trending decays fast).
- Constraints: ≤ `schedule.max_per_source_per_day` per account; ≥ 3 slots between clips from the same source;
  the same clip goes to two IG accounts ≥ 6h apart; manual (`priority=10`) sources take the next free slots.
- If inventory < slots: log a shortage and add to the report (production will catch up next tick).
- If inventory is far above 2 days of need: production stages slow down (mine fewer sources). Write `kv('backlog_days')`.

## Storage (services/storage.py)
Cloudflare R2 via boto3 (S3 API). `put(path) -> public_url` (public bucket/custom domain) or presigned GET (24h).
Delete the object 3 days after `posted`. Dry-run returns `file://` URLs.

## Instagram (services/instagram.py) — official Graph API, Instagram Login
1. `POST /{ig_user_id}/media` with `media_type=REELS, video_url, caption, share_to_feed=true` → container id
2. Poll `GET /{container}?fields=status_code` every 10s up to 10 min (`FINISHED` / `ERROR` / `EXPIRED`)
3. `POST /{ig_user_id}/media_publish creation_id=...` → media id. Then `GET` permalink.
4. Before step 1: `GET /{ig_user_id}/content_publishing_limit`. If at the limit, defer 1h.
Use the current Graph API version from config (`instagram.api_version`). Base host `graph.instagram.com` (Instagram Login) or
`graph.facebook.com` (FB-page flow), configurable. Token refresh: weekly job calls the refresh endpoint for long-lived tokens and
stores the new token in `secrets/ig_<account>.json` (not .env). Alert when < 10 days remain.

## YouTube (services/youtube.py)
- `scripts/yt_oauth.py <account_id>`: InstalledAppFlow, scopes `youtube.upload youtube.readonly yt-analytics.readonly`,
  saves `secrets/yt_<account>.json` (refresh token). Human runs it once per channel.
- Upload: `videos.insert` resumable, `snippet{title,description,tags,categoryId:"20"}`, `status{privacyStatus:public, selfDeclaredMadeForKids:false}`.
- Quota: `db.spend(ctx.db,"youtube",1600,cap)` before upload. If denied, push to the next day's first slot + alert.
- If uploads come back private-locked (unaudited project), alert the human with the audit form link and set `youtube.force_privacy: private`.

## Publish stage (every 3 min)
Due posts (`queued`, `scheduled_at <= now`, `remote_id IS NULL`) → set `posting` → upload to storage → platform publish →
`posted` + remote_id + permalink, render `posted`. Errors: attempts+1, backoff 5/20/60 min, after 3 → `failed` + Telegram alert.
**Never** retry a post that may have succeeded without first checking for its remote id (IG: list recent media and match by caption prefix).
Global pause: `kv('publishing_paused')=1` stops publishing (Telegram /pause).
Campaign CSV: append `date,account,platform,permalink,source_url,channel` to `data/reports/campaign-YYYY-MM-DD.csv`.

## Acceptance
- Dry-run: with 30 fake qa_passed renders, the plan for 3 accounts × 10 slots respects all constraints (unit test)
- Mocked HTTP tests for the IG container flow incl. ERROR and limit reached
- Live check (human present): one post to each platform on a **test** account → posted + permalink
