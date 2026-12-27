# Human-only setup (do once, ~1–2 hours)

Put every value in `.env` (copy it from `.env.example`). Never share `.env` or `secrets/`.

## 1. Gemini API key (runtime brain, separate from Antigravity)
aistudio.google.com → Get API key → `GEMINI_API_KEY`. Start on the free tier; the system makes ~20 calls/day.

## 2. Google Cloud (YouTube)
1. console.cloud.google.com → new project "clipfactory".
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Credentials → API key → `YT_API_KEY` (used for discovery).
4. OAuth consent screen: External. Add your Google account as a test user, **then click "Publish app" (In production)**.
   In "Testing" mode refresh tokens die every 7 days and uploads would silently stop. You'll see an "unverified app" warning when you sign in. Click Advanced → continue (it's your own app).
5. Credentials → OAuth client ID → Desktop app → download JSON to `secrets/google_client.json`.
6. After P08: `python scripts/yt_oauth.py yt_main` → log in with the channel's account.
7. **Quota**: the default is enough for ~6 uploads/day. For 10/day, fill in the YouTube API quota extension / audit form
   (search "YouTube API Services audit and quota extension form"). It takes days to weeks, so start now.

## 3. Instagram (both accounts)
1. Each IG account → Settings → Account type → switch to **Professional (Creator or Business)**.
2. developers.facebook.com → Create app → use case "Manage messaging & content on Instagram" (Instagram API with Instagram Login).
3. Add both IG accounts as **Instagram testers** under App roles, then accept the invite in each IG app (Settings → Website permissions / Apps).
4. Permissions: `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_insights`.
5. Generate a token for each account → exchange for a **long-lived token** (60 days; the system auto-refreshes it after P08).
   Run `python scripts/ig_token.py ig_main` (built in P08) or paste into `.env`: `IG_MAIN_USER_ID`, `IG_MAIN_TOKEN`, `IG_SECOND_USER_ID`, `IG_SECOND_TOKEN`.
   Meta's UI changes often. If a step looks different, follow the current "Instagram API with Instagram Login → Content Publishing" docs.

## 4. Cloudflare R2 (Instagram needs a public video URL)
dash.cloudflare.com → R2 → create bucket `clipfactory` → enable the public r2.dev URL (or a custom domain) →
create an API token (Object Read & Write) → `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_PUBLIC_BASE_URL`.
The free tier (10 GB) is enough because files are deleted 3 days after posting.

## 5. Telegram
@BotFather → /newbot → `TELEGRAM_BOT_TOKEN`. Message your bot, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id` → `TELEGRAM_OWNER_CHAT_ID`.

## 6. Server
Any always-on Linux box (see docs/phases/P11_deploy.md). ~₹800–1,800/month VPS, or an old PC that never sleeps.

## 7. Creators / rights
For each creator you want auto-clipped, add them to `config/profiles/<profile>.yaml → allowed_channels` with a
`rights_basis` (own / permission / clipping_campaign / cc_by) and a `proof` note (campaign link, DM screenshot path, email).
