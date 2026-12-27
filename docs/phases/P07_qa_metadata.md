# P07 — QA + metadata (Fast mode, ~45 min)

## Touch
`stages/qa.py`, `metadata.py` (new), `tests/test_qa.py`

## QA (`rendered → qa_passed | qa_failed`)
Checks (ffprobe/ffmpeg filters, all local):
- 1080x1920, 5s ≤ duration ≤ `editing.max_len + 2`, has audio, size < 200 MB
- integrated loudness −14 ±2 LUFS
- `blackdetect=d=0.5:pix_th=0.1` total black < 10%
- `freezedetect=n=0.003:d=2` total frozen < 30% (gameplay menus)
- `silencedetect=n=-40dB:d=1` total silence < 40%
- the captions file has ≥1 event if captions were expected
On fail: `qa_failed` + notes. If the failure is layout-related, re-queue once with `blur_fill` (variant `retry=1`).
**Approval mode** (`approval.enabled`): passed renders go to `awaiting_approval` until Telegram ✅ (P10 wires the buttons, here just the status + kv flag).

## Metadata (run inside QA after pass, store on the render row)
- YouTube: `title` ≤ 95 chars = clip title + " #Shorts"; description = 2 lines + credit + source link + 3 hashtags; tags from profile.
- Instagram: caption = hook line → 1–2 context lines (account persona tone, Hinglish if `caption_lang` is hinglish) → CTA →
  "🎥 Credit: <channel>" → 5–8 hashtags (3 fixed core + rest rotated from the profile pool, never the same set twice in a row per account).
- Use the clip's LLM title/hook. **No extra LLM call.** Use templates in `profile.caption_templates` with `{hook}`, `{title}`, `{channel}`.
- Uniqueness: if the caption matches any of that account's last 50 captions (>85% similarity, difflib), pick another template.
- Banned words list from config (e.g. "official", "leaked by Rockstar") gets stripped.

## Acceptance
- Unit tests for each QA rule with tiny generated clips (black video, silent video, good video)
- Metadata length limits, hashtag rotation, and uniqueness test
