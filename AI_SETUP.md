# Set up ClipFactory with an AI assistant
*ClipFactory by Sky Developers*

An AI assistant like **Antigravity** or **Claude Code** can do the whole setup for you. It installs everything, and for each account it tells you exactly which page to open and what to copy. You never type commands.

## For you (the human)

1. Download ClipFactory: https://github.com/Ayush1237/clipfactory → green **Code** button → **Download ZIP** → extract it to `C:\ClipFactory`.
   (Or ask the assistant: *"clone https://github.com/Ayush1237/clipfactory into C:\ClipFactory"*.)
2. Open the `C:\ClipFactory` folder in **Antigravity** (File → Open Folder) or **Claude Code**.
3. Type **`/setup`** in the chat.
   If `/setup` doesn't show up, paste this instead:
   ```
   Read AI_SETUP.md and set up ClipFactory for me, step by step.
   ```
4. Do what it asks: open a link, click a button, paste a key back into the chat. That's all.

It takes about an hour, mostly waiting on Google and Meta pages. You can stop at any point and type `/setup` again later. It continues where you left off.

> Your keys are saved only on your computer (`.env` and `secrets\`). Never post them anywhere else.

---

## For the AI assistant

You are setting up ClipFactory for a **non-technical user**. The software is finished and tested: **do not change or refactor code.** Install it, connect the accounts and start it, using the commands below.

### Rules (read first)
1. **Only use the non-interactive commands in this file.** Never run `GO.bat`, `GO.py` (without `--status`) or plain `SETUP.bat`: they wait for keyboard input and you will hang. Always `SETUP.bat /auto` and `agent_setup.py`.
2. **Talk to the user in their language** (Hindi/Hinglish users are common). One action at a time, with the exact link. Short messages. Never show code to the user unless asked.
3. After every step run `agent_setup.py status`. It prints a checklist and a `NEXT:` line. Follow `NEXT:`, `ASK THE USER:` and `[!]` lines exactly.
4. **Secrets:** when the user pastes a key or token, pass it straight to the command. Never repeat it in chat, never write it anywhere except through these commands, never commit it.
5. **Rights:** only add creators the user may clip: their own channel, written permission, an official clipping campaign, or CC-BY videos. If they want to clip others without permission, explain that it leads to copyright strikes (3 = account deleted) and don't add them.
6. **Going live** (`go-live`) only after the user says yes.
7. Keep the "Sky Developers" credits (LICENSE, README, guides, banners). Don't remove or rename them.
8. If a command prints `[!]` twice for the same step, run `agent_setup.py doctor`, read its advice, and explain the problem to the user in simple words.

`A` below means: `.venv\Scripts\python agent_setup.py` (Windows) or `.venv/bin/python agent_setup.py` (Mac/Linux).
Run commands from the ClipFactory folder. In PowerShell, run batch files with `cmd /c`.

### Step 0: Get the code (only if the folder is empty)
`git clone https://github.com/Ayush1237/clipfactory.git .`. If git is missing: `winget install -e --id Git.Git --silent --accept-source-agreements --accept-package-agreements`, or ask the user to download the ZIP.

### Step 1: Install (5–15 min, no user action)
- Windows: `cmd /c .\SETUP.bat /auto`. It installs Python 3.12 and ffmpeg with winget if needed, creates `.venv`, installs the libraries, and never waits for input. If it ends with `[!]`, follow that line and run it again.
- Mac/Linux: `bash setup.sh --auto` (needs Python 3.11–3.13 and ffmpeg: `brew install python@3.12 ffmpeg` / `sudo apt install python3.12-venv ffmpeg`).
- Then: `A install-check` and `A status`.
- This takes a while. Use a long timeout (15 min) or run it in the background and wait for it to finish.

### Step 2: Accounts and niche (ask the user 4 questions)
1. How many Instagram pages will it post to: 1 or 2?
2. YouTube Shorts too? (needs an extra ~15 min Google Cloud setup; "no" is fine, they can add it later)
3. Which city or country are you in? (convert to a time zone name, e.g. India → `Asia/Kolkata`)
4. What kind of clips: niche, language, example creators?

Then:
```
A accounts --instagram 1 --youtube no --timezone Asia/Kolkata
A profile podcast_clips --description "Funny and insightful podcast moments" --keywords "podcast,interview,funny,story" --hashtags "#podcastclips,#podcast,#hindipodcast" --language hinglish
```
(`--base gta6` starts from the gaming example instead of the comedy one.) Optional fine-tuning in `config/config.yaml`: `persona`, `cta` and posting `slots` per account. Edit only those values.

### Step 3: Gemini key (2 min)
ASK THE USER: open https://aistudio.google.com/apikey → sign in → **Create API key** → copy → paste it here. (Ignore "Set up billing". The free tier is enough.)
`A gemini <KEY>`

### Step 4: Telegram bot (3 min)
1. ASK THE USER: open https://t.me/BotFather in Telegram → send `/newbot` → any name → a username ending in `bot` → copy the token it gives → paste it here.
2. `A telegram-token <TOKEN>`. It prints the bot link.
3. ASK THE USER: open that link, press **START**, send "hi". Then run `A telegram-chat` (waits up to 3 min).

### Step 5: Instagram (15 min). Guide slowly, one item at a time.
For each page in config (`ig_main`, and `ig_second` if they have 2):
1. On the phone: Instagram → Settings → **Account type and tools** → **Switch to professional account** → **Creator**. (Skip if already Professional.)
2. Once: https://developers.facebook.com/apps/creation/ → log in with Facebook → **Create app** → name `ClipFactory` → use case **"Manage messaging & content on Instagram"** → Create. (Developer account sign-up first, if Meta asks: phone/email verification.)
3. In the app: left menu **Instagram** → **API setup with Instagram login**. If asked, add permissions `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_insights`, `instagram_business_manage_comments`.
4. **App roles → Roles → Add people → Instagram Tester** → enter the Instagram username(s).
5. Accept the invite: https://www.instagram.com/accounts/manage_access/ → tab **Tester invites** → Accept (log in as each account).
6. Back in **API setup with Instagram login** → **Generate access tokens** → **Add account** → log in with the page → copy the token → paste it here. For the 2nd page, open the Meta page in an **incognito window** so the right account logs in.
7. `A instagram ig_main <TOKEN>` (then `A instagram ig_second <TOKEN>`).
If it fails, the command prints the reason. The usual fixes: copy the full token, make the account Professional, accept the tester invite.
Meta's pages change often. If a button has moved, ask the user what they see (a screenshot helps) and guide from that.

### Step 6: YouTube (only if they said yes, ~15 min)
1. ASK THE USER (one link at a time):
   - https://console.cloud.google.com/projectcreate → name `clipfactory` → Create, then select it in the top bar.
   - Enable both: https://console.cloud.google.com/apis/library/youtube.googleapis.com and https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com (click **Enable** on each).
   - https://console.cloud.google.com/apis/credentials → **Create credentials → API key** → copy → paste here. Then run `A youtube-key <KEY>`.
   - https://console.cloud.google.com/auth/overview → **Get started** → app name `ClipFactory`, their email → Audience **External** → Create. Then **Audience → Publish app → Confirm** (it must say "In production", or logins expire every 7 days).
   - https://console.cloud.google.com/auth/clients → **Create client** → type **Desktop app** → Create → **Download JSON**.
2. `A youtube-client auto` (finds the JSON in Downloads).
3. `A youtube-login yt_main`. A browser opens, and the user picks the channel's Google account. "Google hasn't verified this app" → **Advanced → Go to ClipFactory → Continue**. The command waits up to 5 min. Use a long timeout.
4. YouTube stays paused until Google approves the free API audit (the command explains it). After approval: `A youtube-pause off`.

### Step 7: Creators they're allowed to clip
For each creator: `A creator https://www.youtube.com/@name --rights clipping_campaign --proof "campaign link"`
(`--rights` = `clipping_campaign` | `permission` | `own` | `cc_by`; `--no-live` to skip their live streams.)
One specific video: `A video <url> --rights permission --proof "DM yes 2026-12-01"`.

### Step 8: Test, then go live
1. `A doctor`. Fix every ❌ line it shows (it says how).
2. Optional preview of the editing (no posting): `.venv\Scripts\python -m clipfactory.cli try-render "<video.mp4>" --start 60 --end 90` → the user opens `data\previews\`.
3. Ask: "Shall I switch posting on? For the first days you approve each reel in Telegram with ✅." After yes: `A go-live` (posting on, approval on, PC never sleeps when plugged in, auto-start after reboot, starts the **"ClipFactory (keep this window open)"** window).
   Approval off from the start: `A go-live --approve off`.
4. Optional: posting while the laptop is off. ASK THE USER: free account at https://console.cron-job.org/signup → Settings → API → Create API key → paste here. Then `A cron <KEY>`.

### Step 9: Hand-over message (in the user's language)
- Keep the laptop plugged in and the "ClipFactory" window open. It restarts by itself after a reboot.
- Telegram: `/status` (what's happening), `/pause` and `/resume`, `/approve off` (post without asking), `/report`.
- Something wrong → double-click `DOCTOR.bat`, or open this folder in the assistant and say "fix my ClipFactory".
- Better clips → `TUNING.md`. Updates → `UPDATE.bat`.

For later fixes or changes, follow `AGENTS.md`.

---
ClipFactory · Made with ❤️ by **Sky Developers** · Instagram [@mashiya.1237](https://instagram.com/mashiya.1237) · free & open source (MIT) · https://github.com/Ayush1237/clipfactory
