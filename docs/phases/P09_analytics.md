# P09 — Analytics + learning loop (Fast mode, ~60 min)

## Touch
`stages/analytics.py`, `learn.py` (new), `tests/test_learn.py`

## Collect (daily 02:15, plus a light pass every 6h for posts < 48h old)
- **YouTube**: `videos.list part=statistics` (1 unit/50 ids) for fresh counts. YouTube Analytics `reports.query`
  `ids=channel==MINE, metrics=views,averageViewPercentage,averageViewDuration,likes,comments,shares,subscribersGained,
  dimensions=video, filters=video==id1,id2,...` (data lags 1–3 days).
- **Instagram**: `GET /{media_id}/insights?metric=views,reach,likes,comments,shares,saved,total_interactions`.
  Metric names change over time. Request each one, drop the ones that error, and log them once.
- Store rows in `metrics` with `age_h`. Keep the raw JSON.

## Learn (`learn.py`, writes `data/learned.json`)
- Target per post: `perf = log1p(views_at_48h) - log1p(account_median_views_at_48h)` (use the nearest snapshot to 48h).
- Arms: `layout`, `hook_style`, `length_bucket` (≤25, 26–40, 41–60), `post_hour`, `voice`, `caption_style`, `source_channel`, `profile`.
- Per arm value: Normal-Gamma (or simple mean/var with prior n=3) → Thompson sample → weight in [0.5, 1.5]. 20% exploration.
- Consumers: P04 (length/hook_style weights, source_channel priority), P05 (layout), P08 (slot ordering: best clips at best hours).
- Creators whose clips underperform for 14 days get flagged in the report (never auto-removed).

## Weekly insight (Sunday 09:00, 1 LLM call)
Top 10 / bottom 10 posts with features + aggregated arm stats → 5 concrete recommendations →
`data/reports/weekly-YYYY-WW.md` + Telegram.

## Acceptance
- Unit test: synthetic metrics where `hook_style=question` performs 2× better → its weight > 1.1 after learning
- Analytics with mocked API responses fills `metrics`
