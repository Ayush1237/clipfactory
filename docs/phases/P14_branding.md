# P14 — Auto thumbnails/covers, descriptions, comments, playlists, banner (Fast mode, ~75 min)
Build after P10.

## Touch
`branding/{covers.py,banner.py}`, `stages/branding.py`, `services/{youtube,instagram}.py` (add calls), `metadata.py`,
`assets/branding/` (fonts, logo, colours per account), `tests/test_branding.py`

## 1. Cover / thumbnail for every post (in the render stage, no extra tokens)
- Sample 30 frames in the clip. Score each = sharpness (Laplacian variance) + brightness/contrast + face present & large (mediapipe) + not a black/menu frame.
- Best frame → cover with the hook text in huge bold (2–4 words), account accent colour, outline, small logo corner.
  Sizes: 1080x1920 (Reel cover) and 1280x720 (YouTube thumbnail). Save next to the render.
- Instagram: pass `cover_url` (uploaded to R2) when creating the REELS container. Fall back to `thumb_offset` of the best frame.
- YouTube: `thumbnails.set` after upload (needs a phone-verified channel). **Shorts may ignore custom thumbnails**. Still set it
  (it shows in search/channel views where supported) and log whether it applied. Long-form uploads always get it.

## 2. Descriptions & text (extends P07 metadata, templates only, no LLM call)
- YouTube description template: hook line → 1–2 context lines → "🎥 Original: <creator> <source url>" → channel CTA → 3 hashtags → disclaimer line.
- Auto **first comment** right after posting: a question to drive comments ("Tumhe kya laga? 👇").
  IG: `POST /{media-id}/comments` (needs `instagram_business_manage_comments`). YT: `commentThreads.insert` (scope `youtube.force-ssl`).
  Pinning isn't available via the API. Note this in the report, not as an error.
- **Playlists**: auto-create one YT playlist per profile ("GTA 6 Shorts") and add each upload (`playlistItems.insert`).
- Weekly: refresh descriptions of the top 5 posts of the week with a "More like this 👉 playlist" line (`videos.update`).

## 3. Channel-level branding (weekly job + Telegram `/banner`, `/branding`)
- **YouTube banner**: generate 2560x1440 (all text inside the 1546x423 centre safe area): channel name + tagline + collage of
  this week's 3 best-performing cover frames. Upload with `channelBanners.insert`, then `channels.update brandingSettings.image.bannerExternalUrl`.
  Only replaces it if `branding.auto_banner: true`. Otherwise it sends the preview on Telegram with ✅ to apply.
- **YouTube channel description + keywords**: `channels.update brandingSettings.channel` from the account persona + current top topics.
- **Instagram profile** (bio, profile picture, highlights) **can't be changed via the official API**. The weekly report suggests a bio line + highlight cover images instead (you tap to apply in 30 sec).

## Quota (YouTube, all through db.spend)
thumbnails.set 50, commentThreads.insert 50, playlistItems.insert 50, videos.update 50, channelBanners.insert 50, channels.update 50.
With 10 uploads/day that's ~1,500 extra units, so the quota increase request should cover it. If budget is low, skip extras in this order:
playlist → comment → thumbnail (the upload always comes first).

## Acceptance
- Unit: frame scorer picks the non-black, sharp frame on a fixture with a black first half
- Covers are created at both sizes, and text stays inside the safe margins (bounding box check)
- Mocked HTTP: cover_url passed to IG, thumbnails.set and comment calls made only when budget allows
