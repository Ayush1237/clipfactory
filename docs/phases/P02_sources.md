# P02 — Sources: manual URL, discovery, rights gate (Fast mode, ~60 min)

## Touch
`stages/discover.py`, `stages/rights.py`, `services/youtube.py` (new), `cli.py` (add-url enrich), `tests/test_sources.py`

## Spec
### Manual
`clipfactory add-url <url> --profile gta6 --rights permission --note "DM'd creator 12 Nov"` (already inserts).
Add: enrich title/channel/duration/views via `yt-dlp --dump-json --skip-download` (python API `yt_dlp.YoutubeDL({'skip_download':True,'quiet':True})`).
Manual sources get `priority=10` and jump the queue. Support youtube.com/watch, youtu.be, /shorts/, /live/.

### Automatic discovery (cheap path first)
For each active profile:
1. **Allowlisted channels** (`profile.allowed_channels`): get each channel's uploads playlist
   (`channels.list part=contentDetails`, 1 unit, cache in kv), then `playlistItems.list` (1 unit) for recent uploads within
   `discovery.published_within_hours`, then `videos.list part=statistics,contentDetails` (1 unit per 50 ids).
2. Score: `velocity = views / max(hours_since_publish, 1)`;
   `outlier = views / median(views of channel's last 15 uploads)` (cache the median per channel for 24h);
   `score = 0.6*minmax(velocity) + 0.4*minmax(log1p(outlier))`.
3. Filter: duration between `min_source_s` and `max_source_s`, `views >= min_views`, not already in DB.
4. Insert the top `max_new_sources_per_day` (counted per profile per day) with status `new`.

### Scouting (suggestions only, never auto-clipped)
Once a day per profile: `search.list` (100 units each! cap with `discovery.scout_queries_per_day`, default 2),
`q=keyword, type=video, order=viewCount, publishedAfter=now-72h, regionCode=IN`.
Channels that aren't allowlisted go into `data/reports/scouting-YYYY-MM-DD.md` with channel, top video, velocity, subs.
The human approves by adding them to the profile's `allowed_channels`.

### Rights gate (`stages/rights.py`)
`new → approved` only if: the channel is in `allowed_channels` with a `rights_basis` in `models.RIGHTS_BASIS`,
or the source was added manually with a rights flag. Otherwise `rejected` with a reason.
Copy `rights_basis` and the proof note onto the source row.

### Without API key
Discovery logs one warning and returns 0. Manual URLs still work.

## Acceptance
- Unit tests with mocked API JSON: scoring order, filters, daily cap, rights approve/reject
- Live check (if `YT_API_KEY`): `clipfactory run -s discover -s rights --profile gta6` then `clipfactory status`
