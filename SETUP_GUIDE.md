# ClipFactory Setup Guide
*by Sky Developers · Instagram @mashiya.1237* · [PDF version](setup-guide/ClipFactory-Setup-Guide.pdf)

ClipFactory turns long videos and live streams into short reels and posts them to Instagram (and YouTube Shorts) by itself, every day.

ClipFactory is **free and open source** (MIT License). This guide is for people who have never coded. Follow the steps in order. It takes about **1 hour** the first time, and most of that is clicking "Next" on websites.

> **Easiest way: let an AI assistant do it.** Download the folder (Step 1), open it in **Antigravity** or **Claude Code**, and type **`/setup`**. It installs everything and tells you exactly what to click. Details: [AI_SETUP.md](AI_SETUP.md).

---

## What you need

| Item | Why | Cost |
|---|---|---|
| A Windows 10/11 laptop or PC (Mac/Linux also work) | ClipFactory runs on it | – |
| 8 GB RAM or more, 30 GB free disk space | to edit the videos | – |
| A Google account | for the free Gemini AI key (and YouTube, if you want it) | free |
| 1 or 2 Instagram accounts | where reels are posted | free |
| A Facebook account | to create the free "Meta app" Instagram needs | free |
| Telegram on your phone | reports and remote control | free |

You do **not** need a credit card for any of these.

---

## Step 1: Download ClipFactory

**Option A (easiest):** open https://github.com/Ayush1237/clipfactory → green **Code** button → **Download ZIP**. Right-click the ZIP → **Extract All** → choose `C:\ClipFactory`.

**Option B (gives you 1-click updates):** install Git (`winget install -e --id Git.Git` in a terminal), then:
```
git clone https://github.com/Ayush1237/clipfactory.git C:\ClipFactory
```

> Do not put it inside OneDrive, Desktop or Documents. OneDrive syncing slows it down and can break files. `C:\ClipFactory` is best.

---

## Step 2: Install (one double-click)

1. Open the `C:\ClipFactory` folder.
2. Double-click **`SETUP.bat`**.
   - If Windows says *"Windows protected your PC"*: click **More info** → **Run anyway**.
3. It checks and installs everything: Python, ffmpeg (the video tool) and all libraries.
   - If it installs Python or ffmpeg, it asks you to **close the window and double-click SETUP.bat again**. Do that.
4. When it says **SETUP DONE**, press **Y** to start the GO wizard.

Mac/Linux: open Terminal in the folder and run `bash setup.sh`.

---

## Step 3: Connect your accounts (GO wizard)

The GO wizard (`GO.bat`) opens every web page for you. You click and copy-paste; it saves and tests everything. Press **Enter** (= "A, do all steps").

Finished steps show **[OK]**. You can close it any time and open `GO.bat` again later. It continues where you stopped.

| Step | What you do | Time |
|---|---|---|
| 1. Your accounts | Answer 3 questions: how many Instagram pages (1 or 2), YouTube yes/no, your time zone (e.g. `Asia/Kolkata`) | 1 min |
| 2. Gemini key | Click **Create API key**, copy it, paste it. Ignore "Set up billing". | 2 min |
| 3. YouTube (optional) | Create a Google Cloud project, enable 2 APIs, make a login file, log in. The wizard tells you each click. | 15 min |
| 4. Instagram | Switch each account to **Professional → Creator**, create a free Meta app, add yourself as tester, paste a token. | 15 min |
| 5. Telegram | Create a bot with @BotFather, paste its token, press START in your bot. | 3 min |
| 6. Creators | Paste the YouTube channels you are **allowed** to clip (see "The one rule" below). | 5 min |
| 7. Night mode | Turns posting ON and starts ClipFactory in a new window. | 1 min |
| 8. Cloud posting (optional) | Free cron-job.org key, so reels still post when the laptop is off. | 3 min |

### Tips for the tricky parts

- **Google says "This app isn't verified":** that's your own app. Click **Advanced** → **Go to ClipFactory (unsafe)** → **Continue**.
- **YouTube uploads stay private at first:** new Google projects must pass a free audit before public uploads. The wizard pauses YouTube for you and opens the audit form with suggested answers. After Google approves, open GO.bat and press **Y**.
- **Instagram token step:** Meta's website changes often. If a button looks different, look for *"Instagram → API setup with Instagram login → Generate access tokens"*.
- **Second Instagram account:** generate its token in an **incognito window**, so you log in as the right account.
- **Paste doesn't work in the black window?** Right-click inside it to paste.

---

## Step 4: Run it

After step 7 a window titled **"ClipFactory (keep this window open)"** appears. That's ClipFactory working.

- Keep the laptop **plugged in**. The wizard already stopped it from sleeping.
- To start it again after a restart: double-click **`run_night.bat`**.
- To start it automatically at login: press `Win + R`, type `shell:startup`, press Enter, and put a shortcut to `run_night.bat` in that folder.

What happens by itself:
- every 30 minutes: find new videos → download → AI picks the best moments → edit (captions, hook, zooms, sound effects) → schedule
- reels post at your time slots, up to 10 a day per Instagram account. New pages start slower (4/day in week 1) to stay safe.
- 08:00 every morning: a report on Telegram

---

## Step 5: Control it from your phone (Telegram)

| Send this | It does |
|---|---|
| `/status` | what's queued, posted, failed |
| `/run <youtube link> permission` | clip this video now |
| `/approve on` | you approve each reel with ✅ before it posts (good for week 1) |
| `/approve off` | posts automatically |
| `/pause` · `/resume` | stop / start posting |
| `/report` | today's report |
| `/health` | check that everything works |

---

## The one rule: only clip what you're allowed to clip

Reposting other creators' videos without permission gets copyright strikes, and 3 strikes deletes your account. ClipFactory **only** auto-clips creators you mark as one of these:

- **Clipping campaign:** the creator pays clippers to post their content (Whop, Content Rewards and similar). This is also how you earn per view.
- **Permission:** the creator said yes. Keep the DM or email.
- **Own:** your own channel.
- **Creative Commons:** videos licensed CC-BY on YouTube.

Read [docs/COMPLIANCE.md](docs/COMPLIANCE.md) once.

---

## Make the clips better

Open `config\config.yaml` in Notepad. Everything marked `TUNE` is safe to change: posting times (`slots`), caption language, page tone (`persona`), edit style. [TUNING.md](TUNING.md) explains each one. Restart `run_night.bat` after editing.

To test the editing on any video without posting:
```
.\clipfactory try-render "C:\path\to\video.mp4" --start 60 --end 90
```
(run it in a terminal opened in the ClipFactory folder). The reel is saved in `data\previews\`.

---

## Something broken?

1. Double-click **`DOCTOR.bat`**. It checks keys, accounts, ffmpeg and disk, fixes what it safely can, and tells you what to do about the rest.
2. Telegram: send `/health` or `/errors`.
3. Still stuck: open an issue at https://github.com/Ayush1237/clipfactory/issues (never paste your keys there), or open Claude Code or Antigravity in the folder and say: *"Read AGENTS.md, run the doctor and fix my ClipFactory."*

## Updating

- Downloaded with Git (Option B): double-click **`UPDATE.bat`**.
- Downloaded the ZIP: download the new ZIP and copy your `.env`, `secrets\` folder, `config\config.yaml` and `data\` folder into the new folder.

## Keep these private

`.env` and the `secrets\` folder hold your passwords and tokens. Never send them to anyone, never upload them, never show them in a screenshot.

---
ClipFactory · Made with ❤️ by **Sky Developers** · Instagram [@mashiya.1237](https://instagram.com/mashiya.1237) · free & open source (MIT) · https://github.com/Ayush1237/clipfactory
