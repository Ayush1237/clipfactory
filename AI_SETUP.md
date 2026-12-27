# Set up ClipFactory with an AI assistant
*ClipFactory by Sky Developers*

You can hand the whole setup to an AI coding assistant such as **Claude Code** or **Antigravity**. It installs everything and walks you through the logins. You only click "Allow" on websites and paste what it asks for.

## For you (the human)

1. Download ClipFactory to `C:\ClipFactory`: `git clone https://github.com/Ayush1237/clipfactory.git C:\ClipFactory` (or Download ZIP, see [SETUP_GUIDE.md](SETUP_GUIDE.md)).
2. Open Claude Code or Antigravity **in that folder**.
3. Paste this message:

```
Read AI_SETUP.md in this folder and follow the "For the AI assistant" section to set up ClipFactory for me.
Install everything, then guide me through connecting my accounts one step at a time.
```

4. Answer its questions. When it asks for a key or token, paste it in the chat or straight into the window it names.

> Your keys end up in `.env` and `secrets\` on your own computer. Never post them anywhere else.

---

## For the AI assistant

You are setting up ClipFactory for a non-technical user. The software is finished and tested: **do not rewrite or refactor code.** Your job is to install it, fill in the configuration, connect the accounts and start it. Keep messages short and give the user one action at a time, with the exact link to open.

### Ground rules
- Keep the "Sky Developers" credits (LICENSE copyright line, README, guides, wizard banners). Do not remove or rename them.
- Never print, echo or repeat secrets (API keys, tokens, `.env` contents, files in `secrets/`). Write them to files; confirm with "[saved]".
- Never commit or upload `.env`, `secrets/`, `config/config.yaml` or `data/`.
- Posting uses only official APIs. Never add browser automation for Instagram or YouTube.
- Keep `safety.require_rights_basis: true`. Only add creators the user may clip: own, permission, clipping campaign, or CC-BY (see `docs/COMPLIANCE.md`). If the user asks to clip creators without rights, explain the strike risk and do not add them.
- Leave `DRY_RUN=true` until every account is connected and the user agrees to go live.

### 1. Install
- **Windows:** run `SETUP.bat`. If it installs Python or ffmpeg, it stops and asks for a restart of the window; open a new terminal and run it again. You can also do it by hand:
  ```
  py -3.12 -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt -c constraints.txt
  .venv\Scripts\python -m pip install -e .
  copy config\config.example.yaml config\config.yaml
  copy .env.example .env
  ```
  ffmpeg missing: `winget install -e --id Gyan.FFmpeg`, then open a new terminal.
- **Mac/Linux:** `bash setup.sh` (needs Python 3.11–3.13 and ffmpeg from brew/apt).
- Check: `.venv\Scripts\python GO.py --status` prints a checklist. `[OK]` = done.
- Optional self-test (3 min): `.venv\Scripts\python scripts\make_fixture.py` then `.venv\Scripts\python -m pytest -q`.

Below, `PY` means `.venv\Scripts\python` on Windows and `.venv/bin/python` on Mac/Linux.

### 2. Accounts in config
Ask the user: how many Instagram pages (1 or 2)? YouTube Shorts too (yes/no)? Time zone? Niche (what kind of clips)?
Edit `config/config.yaml`:
- `timezone:` → their IANA zone (e.g. `Asia/Kolkata`).
- `accounts:` → delete the `ig_second` block if they have 1 page; delete the `yt_main` block if no YouTube.
- Per account: `persona`, `cta`, `caption_lang` (hinglish | hindi | english | source | none) and `slots` (posting times in their time zone).
- Niche: copy `config/profiles/gta6.yaml` or `funny_clips.yaml` to a new profile file, change `name`, `description`, `keywords`, `moment_hints`, `hashtags`, then put the profile name in `active_profiles` and each account's `profiles`.

### 3. Gemini key (required)
User opens https://aistudio.google.com/apikey → **Create API key** → pastes it. Write `GEMINI_API_KEY=<key>` in `.env`.

### 4. Telegram (strongly recommended)
1. User opens https://t.me/BotFather → `/newbot` → any name → username ending in `bot` → pastes the token. Save it as `TELEGRAM_BOT_TOKEN`.
2. User opens their new bot and presses **START**.
3. Get the chat id: `PY -c "import requests,os;from dotenv import load_dotenv;load_dotenv();t=os.environ['TELEGRAM_BOT_TOKEN'];print([u['message']['chat']['id'] for u in requests.get(f'https://api.telegram.org/bot{t}/getUpdates').json()['result'] if 'message' in u][-1:])"` and save it as `TELEGRAM_OWNER_CHAT_ID`.
Or simply run `PY GO.py --step 5` in a terminal the user can see. It does all of this.

### 5. Instagram (required)
The steps need the user's phone and browser. Easiest: run `PY GO.py --step 4` in a visible terminal. It opens each page and verifies the token. Manual route:
1. Each IG account: Settings → Account type and tools → **Switch to professional account → Creator**.
2. https://developers.facebook.com/apps/creation/ → app name `ClipFactory` → use case **"Manage messaging & content on Instagram"**.
3. In the app: Instagram → **API setup with Instagram login** → add permissions `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_insights`, `instagram_business_manage_comments`.
4. App roles → Roles → Add people → **Instagram Tester** → their username(s). Accept at https://www.instagram.com/accounts/manage_access/ (tab "Tester invites").
5. **Generate access tokens** → Add account → log in → copy the token.
6. Save it: `PY scripts/ig_token.py ig_main <TOKEN>` (and `ig_second` for the 2nd page; with `--app-secret <app secret>` it is upgraded to a 60-day token, which ClipFactory refreshes automatically).

Alternative for Business Manager users: `IG_CONNECT.bat` (Meta system-user token that never expires).

### 6. YouTube (optional)
Run `PY GO.py --step 3` in a visible terminal. It walks through: Google Cloud project → enable *YouTube Data API v3* and *YouTube Analytics API* → API key (`YT_API_KEY`) → OAuth consent screen (External, then **Publish app**) → Desktop OAuth client JSON to `secrets/google_client.json` → browser login (`PY scripts/yt_oauth.py yt_main`).
New Google projects upload as private until the free audit passes. The wizard pauses YouTube and opens the audit form. Tell the user to run `GO.bat` → **Y** after approval.

### 7. Creators the user may clip
Run `PY GO.py --step 6` (it resolves channel links), or edit `config/profiles/<profile>.yaml → allowed_channels`:
```yaml
allowed_channels:
  - channel_id: UCxxxxxxxxxxxxxxxxxxxxxx
    name: "Creator Name"
    rights_basis: clipping_campaign     # own | permission | clipping_campaign | cc_by
    proof: "campaign link or 'DM yes on 2026-12-01'"
    live: true
```
Single video: `PY -m clipfactory.cli add-url <url> --profile <profile> --rights permission --note "<proof>"`.

### 8. Test, then go live
1. `PY -m clipfactory.cli doctor`. Fix every `fail` line (the output says how).
2. Test edit: `PY -m clipfactory.cli try-render <video.mp4> --start 60 --end 90` → user checks `data/previews/`.
3. With the user's OK: `PY GO.py --step 7`. It sets `DRY_RUN=false`, stops the PC from sleeping and opens the **"ClipFactory (keep this window open)"** window (`run_night.bat`).
4. Recommend `/approve on` in Telegram for the first days, so the user approves each reel.
5. Optional: `PY GO.py --step 8` (cron-job.org, posts while the laptop is off).

### 9. Hand-over message to the user
Tell them: keep the laptop plugged in; `run_night.bat` restarts it; Telegram `/status`, `/pause`, `/resume`, `/report`; `DOCTOR.bat` when something looks wrong; `TUNING.md` to improve clips.

For later fixes or changes, follow `AGENTS.md`.

---
ClipFactory · Made with ❤️ by **Sky Developers** · free & open source (MIT) · https://github.com/Ayush1237/clipfactory
