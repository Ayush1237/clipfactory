# ClipFactory Setup (Hinglish, short version)
*by Sky Developers · Instagram @mashiya.1237* · [PDF guide](setup-guide/ClipFactory-Setup-Guide.pdf)

ClipFactory lambi videos aur live streams se khud reels banata hai aur Instagram (aur YouTube Shorts) pe roz post karta hai.
Yeh bilkul **free** hai (open source).
Pura detail English mein: [SETUP_GUIDE.md](SETUP_GUIDE.md).

> **Sabse aasaan tarika:** folder download karo (Step 1), use **Antigravity** ya **Claude Code** mein kholo aur chat mein **`/setup`** likho. Woh sab install karega aur har step pe batayega kya click karna hai. Tumhe koi command nahi likhni.

## Kya chahiye
- Windows laptop/PC (8 GB RAM, 30 GB free space). Mac/Linux bhi chalega.
- Google account, 1 ya 2 Instagram accounts, Facebook account, phone pe Telegram.
- Credit card **nahi** chahiye. Sab free hai.

## Step 1: Download
https://github.com/Ayush1237/clipfactory kholo → green **Code** button → **Download ZIP** → Extract karke `C:\ClipFactory` mein rakho.
(OneDrive / Desktop mein mat rakho.)

## Step 2: Install (bas double-click)
`SETUP.bat` pe double-click karo.
- "Windows protected your PC" aaye to: **More info → Run anyway**.
- Agar woh Python ya ffmpeg install kare, to window band karke **SETUP.bat dobara chalao**.
- **SETUP DONE** aane pe **Y** dabao → GO wizard khulega.

## Step 3: Accounts connect karo (GO wizard)
`GO.bat` har website khud kholta hai. Tum click karo, copy-paste karo, baaki sab woh save aur test karta hai.
Enter dabao = saare steps ek ke baad ek. Jo ho gaya uske aage **[OK]** dikhega. Beech mein band karo, baad mein `GO.bat` phir se kholo, wahi se continue hoga.

1. **Accounts:** kitne Instagram pages (1/2), YouTube chahiye ya nahi, time zone (`Asia/Kolkata`)
2. **Gemini key:** "Create API key" → copy → paste (billing wala ignore karo)
3. **YouTube (optional):** Google Cloud project + login. Wizard har click batata hai.
   "App isn't verified" aaye to: **Advanced → Go to ClipFactory → Continue**.
4. **Instagram:** account ko **Professional → Creator** banao, free Meta app banao, token paste karo.
   Doosre account ka token **incognito window** mein banao.
5. **Telegram:** @BotFather mein `/newbot` → token paste → apne bot mein **START** dabao.
6. **Creators:** sirf woh YouTube channels daalo jinko clip karne ki **permission** hai (neeche padho).
7. **Night mode:** posting ON + ClipFactory nayi window mein start.
8. **Cloud posting (optional):** laptop band ho tab bhi reels post hongi.

## Step 4: Chalao
"ClipFactory (keep this window open)" wali window band mat karo. Laptop **charging pe** rakho.
Restart ke baad: `run_night.bat` double-click.
Har subah 08:00 baje Telegram pe report aayegi.

## Telegram commands
`/status` kya chal raha hai · `/approve on` har reel pehle tum ✅ karoge · `/approve off` auto post
`/pause` `/resume` posting band/chalu · `/report` · `/health` sab theek hai ya nahi

## Sabse important rule
Bina permission doosron ki video clip karoge to **copyright strike** aayega (3 strike = account delete).
Sirf yeh clip karo: **clipping campaign** (creator paise deta hai clip karne ke), **permission** (creator ne haan bola, DM sambhal ke rakho), **apna channel**, ya **Creative Commons** videos.

## Problem aaye to
1. `DOCTOR.bat` double-click: khud check karke batata hai kya galat hai.
2. Telegram pe `/health` bhejo.
3. GitHub pe issue daalo: https://github.com/Ayush1237/clipfactory/issues (apni keys kabhi mat daalna)
4. Claude Code / Antigravity folder mein kholo aur bolo: *"Read AGENTS.md, run the doctor and fix my ClipFactory."*

**`.env` file aur `secrets` folder kabhi kisi ko mat bhejna.** Inme tumhare passwords/tokens hain.

---
ClipFactory · Made with ❤️ by **Sky Developers** · Instagram [@mashiya.1237](https://instagram.com/mashiya.1237) · free & open source (MIT) · https://github.com/Ayush1237/clipfactory
