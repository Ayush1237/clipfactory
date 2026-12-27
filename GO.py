"""ClipFactory GO (by Sky Developers): one-file setup + launch wizard (Windows-friendly).

Double-click GO.bat (or run: .venv\\Scripts\\python GO.py). Every step can be re-run; finished steps are marked [OK].
It opens the right web pages, you click/copy, it saves keys, logs in, verifies, and starts the night run.
Secrets are only written to .env and secrets\\ (never printed)."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
_WINGET_LINKS = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"
if _WINGET_LINKS.is_dir() and str(_WINGET_LINKS) not in os.environ.get("PATH", ""):  # ffmpeg just installed by winget
    os.environ["PATH"] = str(_WINGET_LINKS) + os.pathsep + os.environ.get("PATH", "")


def find_repo() -> Path:
    for c in (HERE, HERE.parent):
        if (c / "src" / "clipfactory" / "cli.py").exists():
            return c.resolve()
    sys.exit("Can't find ClipFactory. Keep GO.py in the main ClipFactory folder (next to the src folder).")


REPO = find_repo()
sys.path.insert(0, str(REPO / "src"))
os.chdir(REPO)
ENV = REPO / ".env"
SECRETS = REPO / "secrets"
SECRETS.mkdir(exist_ok=True)
BACKUP = REPO / ".backup" / ("go-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
PY = sys.executable
RUN_NIGHT_BAT = (
    "@echo off\r\ntitle ClipFactory (keep this window open)\r\ncd /d \"%~dp0\"\r\nset PYTHONUTF8=1\r\n"
    "rem single instance: daemon.lock is held by the running copy\r\n:loop\r\n"
    "if exist \"data\\UPDATING\" (echo Update in progress, waiting... & timeout /t 15 >nul & goto loop)\r\n"
    "\".venv\\Scripts\\python.exe\" -m clipfactory.cli daemon\r\n"
    "if %errorlevel%==3 (echo Another ClipFactory window is already running. Closing this one. & timeout /t 8 >nul & exit /b)\r\n"
    "echo Restarting in 20s...\r\ntimeout /t 20 >nul\r\ngoto loop\r\n")
RIGHTS = {"1": "clipping_campaign", "2": "permission", "3": "own", "4": "cc_by"}


# ---------------------------------------------------------------- helpers
def line(t=""):
    print(t, flush=True)


def title(t):
    line("\n" + "=" * 64 + f"\n  {t}\n" + "=" * 64)


def ask(prompt: str, default: str | None = None) -> str:
    d = f" [{default}]" if default else ""
    v = input(f"> {prompt}{d}: ").strip().strip('"')
    return v or (default or "")


def yes(prompt: str, default: bool = True) -> bool:
    v = input(f"> {prompt} ({'Y/n' if default else 'y/N'}): ").strip().lower()
    return default if not v else v.startswith("y")


def wait(msg: str = "Press Enter when done"):
    input(f"  ... {msg} ")


def open_url(url: str, what: str = ""):
    line(f"  Opening: {url}" + (f"  ({what})" if what else ""))
    try:
        webbrowser.open(url)
    except Exception:
        pass


def backup(p: Path):
    if p.exists():
        dst = BACKUP / p.relative_to(REPO)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            shutil.copy2(p, dst)


def env_get(key: str) -> str:
    if ENV.exists():
        for ln in ENV.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith(f"{key}="):
                return ln.split("=", 1)[1].strip()
    return ""


def env_set(key: str, value: str):
    if not ENV.exists() and (REPO / ".env.example").exists():
        shutil.copy2(REPO / ".env.example", ENV)
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    for i, ln in enumerate(lines):
        if ln.strip().startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


def cfg_text() -> str:
    p = REPO / "config" / "config.yaml"
    if not p.exists():  # a step was run before step 1: start from the defaults
        shutil.copy2(REPO / "config" / "config.example.yaml", p)
    return p.read_text(encoding="utf-8")


def cfg_write(t: str):
    p = REPO / "config" / "config.yaml"
    backup(p)
    p.write_text(t, encoding="utf-8")


def load_cfg() -> dict:
    from clipfactory.config import load_config
    return load_config()


def ctx():
    from clipfactory.cli import make_ctx
    return make_ctx()


def http_get(url: str, **params):
    import requests
    r = requests.get(url, params=params, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"raw": r.text[:300]}


def accounts(platform: str) -> list[dict]:
    return [a for a in load_cfg().get("accounts", []) if a.get("platform") == platform]


# ---------------------------------------------------------------- 1. install + accounts
def ok_update() -> bool:
    """Installed = the libraries import and config/config.yaml + .env exist."""
    try:
        import faster_whisper, google.genai, yt_dlp, cv2  # noqa: F401
    except Exception:
        return False
    return (REPO / "config" / "config.yaml").exists() and ENV.exists() and shutil.which("ffmpeg") is not None


def _drop_account(t: str, acc_id: str) -> str:
    """Remove one '- id: <acc_id>' block from the accounts list in config.yaml text."""
    out, skip = [], False
    for ln in t.splitlines():
        s = ln.strip()
        if s.startswith("- id:"):
            skip = s.split(":", 1)[1].strip() == acc_id
        elif skip and ln and not ln.startswith((" ", "\t")):
            skip = False  # next top-level key ends the accounts list
        if not skip:
            out.append(ln)
    return "\n".join(out) + "\n"


def do_update():
    title("1. Install check + your accounts")
    from clipfactory import __version__
    line(f"  ClipFactory v{__version__}  ({REPO})")
    if shutil.which("ffmpeg") is None:
        line("  [!] ffmpeg not found. Close this window, run SETUP.bat again (it installs ffmpeg), then reopen GO.bat.")
    try:
        import faster_whisper, google.genai, yt_dlp, cv2  # noqa: F401
        line("  [OK] Python libraries installed")
    except Exception as e:
        line(f"  [!] Missing library ({e}). Run SETUP.bat again.")
        return
    cfgp = REPO / "config" / "config.yaml"
    if not ENV.exists():
        shutil.copy2(REPO / ".env.example", ENV)
    if cfgp.exists():
        if not yes("Answer the account questions again (Instagram pages, YouTube, time zone)? "
                   "This resets config/config.yaml to the default; a backup is kept", False):
            line("  [OK] config/config.yaml already set up")
            return
        backup(cfgp)
    shutil.copy2(REPO / "config" / "config.example.yaml", cfgp)
    t = cfg_text()
    ids = [a["id"] for a in load_cfg().get("accounts", [])]
    n = ask("How many Instagram pages will you post to? (1 or 2)", "2" if "ig_second" in ids else "1")
    if n.strip() == "1" and "ig_second" in ids:
        t = _drop_account(t, "ig_second")
    if "yt_main" in ids and not yes("Do you also want to post YouTube Shorts? (needs a Google Cloud setup)", True):
        t = _drop_account(t, "yt_main")
    tz = ask("Your time zone (posting times use it)", re.search(r"^timezone:\s*(\S+)", t, re.M).group(1))
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        t = re.sub(r"^timezone:\s*\S+", f"timezone: {tz}", t, count=1, flags=re.M)
    except Exception:
        line(f"  [!] '{tz}' is not a time zone name (examples: Asia/Kolkata, Asia/Dubai, America/New_York). Kept the old one.")
    cfg_write(t)
    line("  [OK] saved config/config.yaml. Fine-tune niche, captions and posting times later (TUNING.md).")


# ---------------------------------------------------------------- 2. gemini
def ok_gemini() -> bool:
    return bool(env_get("GEMINI_API_KEY"))


def do_gemini():
    title("2. Gemini key (free, no card)")
    if not env_get("GEMINI_API_KEY") or yes("Replace the saved Gemini key?", False):
        open_url("https://aistudio.google.com/apikey", "Create API key -> copy. Ignore 'Set up billing'")
        k = ask("Paste Gemini key")
        if k:
            env_set("GEMINI_API_KEY", k)
    line("  Testing Gemini (max ~60 s)...")
    try:
        from clipfactory.services.llm import LLM
        out = LLM(ctx()).json('Reply with JSON {"ok": true}')
        line("  [OK] Gemini works" if out else "  [!] Gemini busy/unavailable right now. The system retries later and has fallbacks.")
    except Exception as e:
        line(f"  [!] Gemini test error: {str(e)[:200]}")


# ---------------------------------------------------------------- 3. youtube
def ok_youtube() -> bool:
    yts = accounts("youtube")
    if not yts:  # YouTube not wanted (GO step 1)
        return True
    return bool(env_get("YT_API_KEY")) and all((SECRETS / f"yt_{a['id']}.json").exists() for a in yts)


AUDIT_TEXT = """  Suggested answers for the YouTube API audit / quota form:
  - What does your app do: "Personal tool that uploads my own edited short clips (with creator credit and
    permission / official clipping campaigns) to my own YouTube channel, and reads my channel analytics."
  - Who uses it: "Only me (the channel owner). No other users."
  - Quota needed: 20,000 units/day (about 10 uploads + analytics)."""


def do_youtube():
    title("3. Connect YouTube")
    yts = accounts("youtube")
    if not yts:
        line("  No YouTube account in config. Skipping.")
        return
    line("  A) Create a Google Cloud project (name it: clipfactory). Skip if you already have one.")
    open_url("https://console.cloud.google.com/projectcreate")
    wait("Project created and selected (top bar)? Press Enter")
    line("  B) Enable the 2 APIs: click ENABLE on each page.")
    open_url("https://console.cloud.google.com/apis/library/youtube.googleapis.com")
    open_url("https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com")
    wait()
    if not env_get("YT_API_KEY") or yes("Replace the saved YouTube API key?", False):
        line("  C) API key: Create credentials -> API key -> copy it.")
        open_url("https://console.cloud.google.com/apis/credentials")
        k = ask("Paste YouTube API key")
        if k:
            env_set("YT_API_KEY", k)
    code, d = http_get("https://www.googleapis.com/youtube/v3/channels", part="id",
                       id="UC_x5XG1OV2P6uZZ5FSM9Ttw", key=env_get("YT_API_KEY"))
    line("  [OK] API key works" if code == 200 else f"  [!] API key test failed: {str(d)[:200]}")

    client = SECRETS / "google_client.json"
    if not client.exists() or yes("Re-download the OAuth client file?", False):
        line("""  D) OAuth consent screen (Google Auth Platform):
     - Get started -> App name: ClipFactory, your email -> Audience: External -> your email -> Create
     - Left menu 'Audience' -> click 'PUBLISH APP' -> Confirm  (status must say 'In production')""")
        open_url("https://console.cloud.google.com/auth/overview")
        wait("Consent screen created and PUBLISHED? Press Enter")
        line("  E) Clients -> Create client -> Application type: Desktop app -> Create -> DOWNLOAD JSON")
        open_url("https://console.cloud.google.com/auth/clients")
        wait("JSON downloaded? Press Enter")
        found = sorted(glob.glob(str(Path.home() / "Downloads" / "client_secret*.json")), key=os.path.getmtime)
        src = found[-1] if found else ask("Couldn't find it in Downloads. Paste the full path of the JSON file")
        if src and Path(src).exists():
            shutil.copy2(src, client)
            line("  [OK] saved secrets\\google_client.json")
        else:
            line("  [!] OAuth client file missing. Run this step again.")
            return
    from google_auth_oauthlib.flow import InstalledAppFlow
    from clipfactory.services.youtube import SCOPES, save_oauth_token
    for a in yts:
        tok = SECRETS / f"yt_{a['id']}.json"
        if tok.exists() and not yes(f"{a['id']} already logged in. Log in again?", False):
            continue
        line(f"\n  F) Log in for '{a['id']}': a browser opens. Choose the Google account of your YouTube CHANNEL.")
        line("     If you see 'Google hasn't verified this app': click Advanced -> Go to ClipFactory (unsafe) -> Continue.")
        wait("Press Enter to open the login")
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
            creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
            save_oauth_token(load_cfg(), a["id"], creds)
            from googleapiclient.discovery import build
            ch = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
                part="snippet", mine=True).execute().get("items", [])
            line(f"  [OK] {a['id']} connected to channel: {ch[0]['snippet']['title'] if ch else '(no channel found!)'}")
        except Exception as e:
            line(f"  [!] YouTube login failed: {str(e)[:300]}")

    line("""
  IMPORTANT: new Google projects can only upload as PRIVATE (locked) until Google approves an audit.
  Uploading now would waste your daily quota on videos nobody sees.""")
    if yes("Pause YouTube posting until the audit is approved? (recommended)", True):
        set_youtube_paused(True)
    open_url("https://support.google.com/youtube/contact/yt_api_form", "YouTube API audit / quota form")
    line(AUDIT_TEXT)
    wait("Submit the form now or later. Press Enter to continue")


def set_youtube_paused(paused: bool):
    """Pausing = YouTube accounts get no profiles, so nothing is rendered or uploaded for them (saves laptop time)."""
    t = cfg_text()
    out, in_yt = [], False
    for ln in t.splitlines():
        s = ln.strip()
        if s.startswith("- id:"):
            in_yt = False
        if s == "platform: youtube":
            in_yt = True
        if in_yt and s.startswith("profiles:") and paused and "#paused" not in ln:
            ind = ln[: len(ln) - len(ln.lstrip())]
            out.append(f"{ind}profiles: []    #paused {s.split(':', 1)[1].strip()}")
            continue
        if in_yt and "#paused" in ln and not paused:
            ind = ln[: len(ln) - len(ln.lstrip())]
            out.append(f"{ind}profiles: {ln.split('#paused', 1)[1].strip()}")
            continue
        out.append(ln)
    cfg_write("\n".join(out) + "\n")
    line("  [OK] YouTube posting " + ("PAUSED (run GO again to resume after the audit)" if paused else "RESUMED"))


# ---------------------------------------------------------------- 4. instagram
def ok_instagram() -> bool:
    igs = accounts("instagram")
    return bool(igs) and all((SECRETS / f"ig_{a['id']}.json").exists() for a in igs)


def do_instagram():
    title("4. Connect Instagram accounts")
    igs = accounts("instagram")
    if not igs:
        line("  No Instagram account in config/config.yaml. Skipping.")
        return
    line("  A) On your phone, for EACH account: Instagram -> Settings -> Account type and tools ->")
    line("     Switch to professional account -> Creator.")
    wait("Account(s) are Professional? Press Enter")
    line("""  B) Create the Meta app (once):
     Create app -> name: ClipFactory -> use case: 'Manage messaging & content on Instagram' -> Create.""")
    open_url("https://developers.facebook.com/apps/creation/")
    wait("App created? Press Enter")
    line("""  C) In the app: Instagram -> 'API setup with Instagram login'.
     1. Add permissions if asked: instagram_business_basic, instagram_business_content_publish,
        instagram_business_manage_insights, instagram_business_manage_comments
     2. App roles -> Roles -> Add people -> 'Instagram Tester' -> add your Instagram username(s).""")
    wait("Testers added? Press Enter")
    line("  D) Accept the tester invite in EACH account (log in to each, tab 'Tester invites' -> Accept).")
    open_url("https://www.instagram.com/accounts/manage_access/")
    wait("Invite accepted (in every account)? Press Enter")
    for a in igs:
        f = SECRETS / f"ig_{a['id']}.json"
        if f.exists() and not yes(f"{a['id']} already connected. Replace its token?", False):
            continue
        line(f"\n  E) Token for '{a['id']}': back in 'API setup with Instagram login' -> Generate access tokens ->")
        line("     Add account -> log in with THIS account (for a 2nd account use an incognito window) -> copy token.")
        tok = ask(f"Paste token for {a['id']}")
        if not tok:
            continue
        code, me = http_get("https://graph.instagram.com/me", fields="user_id,username,account_type", access_token=tok)
        if code != 200 or "error" in me:
            line(f"  [!] Token check failed: {str(me)[:250]}")
            continue
        uid = me.get("user_id") or me.get("id")
        backup(f)
        f.write_text(json.dumps({"token": tok, "user_id": uid, "username": me.get("username"),
                                 "expires_at": (datetime.now(timezone.utc) + timedelta(days=60)).isoformat()}))
        line(f"  [OK] {a['id']} = @{me.get('username')} ({me.get('account_type', '?')})")
        try:
            from clipfactory.services.instagram import IG
            used, total = IG(ctx(), a).publishing_limit()
            line(f"  [OK] posting permission works ({used}/{total} posts used in last 24h)")
        except Exception as e:
            line(f"  [!] Publish permission check failed: {str(e)[:250]}  (add instagram_business_content_publish)")


# ---------------------------------------------------------------- 5. telegram
def ok_telegram() -> bool:
    return bool(env_get("TELEGRAM_BOT_TOKEN") and env_get("TELEGRAM_OWNER_CHAT_ID"))


def do_telegram():
    title("5. Telegram bot (reports + remote control)")
    if not env_get("TELEGRAM_BOT_TOKEN") or yes("Replace bot token?", False):
        line("  In BotFather: send /newbot -> any name -> username ending in 'bot' -> copy the token.")
        open_url("https://t.me/BotFather")
        tok = ask("Paste bot token")
        if not tok:
            return
        env_set("TELEGRAM_BOT_TOKEN", tok)
    tok = env_get("TELEGRAM_BOT_TOKEN")
    code, me = http_get(f"https://api.telegram.org/bot{tok}/getMe")
    if code != 200:
        line(f"  [!] Bot token invalid: {str(me)[:200]}")
        return
    uname = me["result"]["username"]
    line(f"  Now open your bot and press START (or send 'hi'): https://t.me/{uname}")
    open_url(f"https://t.me/{uname}")
    line("  Waiting up to 2 minutes for your message...")
    chat = None
    for _ in range(24):
        _, up = http_get(f"https://api.telegram.org/bot{tok}/getUpdates")
        for u in up.get("result", []):
            m = u.get("message") or {}
            if m.get("chat", {}).get("id"):
                chat = str(m["chat"]["id"])
        if chat:
            break
        time.sleep(5)
    if not chat:
        line("  [!] No message received. Run this step again.")
        return
    env_set("TELEGRAM_OWNER_CHAT_ID", chat)
    import requests
    requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                  data={"chat_id": chat, "text": "ClipFactory (by Sky Developers) connected. Send /status anytime."}, timeout=30)
    line("  [OK] Telegram connected. Check your phone.")


# ---------------------------------------------------------------- 6. creators
def ok_sources() -> bool:
    try:
        cfg = load_cfg()
        for name in cfg.get("active_profiles", []):
            if cfg["profiles"].get(name, {}).get("allowed_channels"):
                return True
        c = ctx()
        return c.db.execute("SELECT COUNT(*) FROM sources WHERE status IN ('approved','new') AND rights_basis IS NOT NULL "
                            "AND video_id NOT LIKE 'local_%'").fetchone()[0] > 0
    except Exception:
        return False


def resolve_channel(url: str) -> tuple[str | None, str | None]:
    url = url.strip()
    m = re.search(r"/channel/(UC[\w-]{22})", url)
    if m:
        cid = m.group(1)
        code, d = http_get("https://www.googleapis.com/youtube/v3/channels", part="snippet", id=cid,
                           key=env_get("YT_API_KEY"))
        items = d.get("items", []) if code == 200 else []
        return cid, (items[0]["snippet"]["title"] if items else None)
    m = re.search(r"(@[\w.\-]+)", url)
    if m and env_get("YT_API_KEY"):
        code, d = http_get("https://www.googleapis.com/youtube/v3/channels", part="snippet", forHandle=m.group(1),
                           key=env_get("YT_API_KEY"))
        items = d.get("items", []) if code == 200 else []
        if items:
            return items[0]["id"], items[0]["snippet"]["title"]
    try:  # fallback without API
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True, "playlist_items": "0"}) as y:
            info = y.extract_info(url if url.startswith("http") else f"https://www.youtube.com/{url}", download=False)
        return info.get("channel_id") or info.get("id"), info.get("channel") or info.get("title")
    except Exception:
        return None, None


def pick_rights() -> str:
    line("     Rights: 1) clipping campaign  2) creator gave permission  3) my own channel  4) Creative Commons")
    return RIGHTS.get(ask("Choose 1-4", "1"), "clipping_campaign")


def do_sources():
    title("6. Creators / videos you are ALLOWED to clip")
    line("  Only add creators from a clipping campaign, who gave you permission, or your own channel.")
    line("  (Clipping other creators without permission = copyright strikes = banned accounts.)")
    import yaml
    cfg = load_cfg()
    profile = ask("Profile", (cfg.get("active_profiles") or ["gta6"])[0])
    pfile = REPO / "config" / "profiles" / f"{profile}.yaml"
    if not pfile.exists():
        line(f"  [!] {pfile} not found")
        return
    data = yaml.safe_load(pfile.read_text(encoding="utf-8")) or {}
    allowed = data.get("allowed_channels") or []
    added = 0
    while True:
        url = ask("Creator channel link (e.g. https://youtube.com/@name), Enter to finish")
        if not url:
            break
        cid, name = resolve_channel(url)
        if not cid:
            line("  [!] Couldn't find that channel. Try the full channel link.")
            continue
        if any(c.get("channel_id") == cid for c in allowed):
            line(f"  already added: {name}")
            continue
        rb = pick_rights()
        proof = ask("Proof (campaign link / 'DM yes on <date>')", "")
        live = yes("Also clip their LIVE streams?", True)
        allowed.append({"channel_id": cid, "name": name or cid, "rights_basis": rb, "proof": proof, "live": live})
        added += 1
        line(f"  [OK] added {name} ({rb})")
    if added:
        backup(pfile)
        data["allowed_channels"] = allowed
        pfile.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        line(f"  [OK] saved {added} creator(s) to {pfile.name}")
    while True:
        v = ask("Specific video link to clip now (Enter to finish)")
        if not v:
            break
        rb = pick_rights()
        subprocess.run([PY, "-m", "clipfactory.cli", "add-url", v, "--profile", profile, "--rights", rb,
                        "--note", ask("Proof", "")])
    if not ok_sources():
        line("  [!] No approved creators/videos yet. The system will run but have nothing to post.")


# ---------------------------------------------------------------- 7. night mode
def ok_night() -> bool:
    return env_get("DRY_RUN").lower() == "false"


def do_night():
    title("7. Night mode: go live and start")
    missing = [n for n, f in (("Instagram", ok_instagram), ("creators/videos", ok_sources)) if not f()]
    if missing:
        line(f"  [!] Not ready: {', '.join(missing)}.")
        if not yes("Start anyway?", False):
            return
    env_set("DRY_RUN", "false")
    t = cfg_text()
    t = re.sub(r"(\napproval:[^\n]*\n[ \t]+enabled:[ \t]*)\w+", r"\1false", t)
    t = re.sub(r"(\nreview:[^\n]*\n(?:[ \t]+.*\n)*?[ \t]+min_score:[ \t]*)[\d.]+", r"\g<1>7", t)
    cfg_write(t)
    line("  [OK] DRY_RUN=false, approval off, reviewer min score 7 (only strong clips post unattended)")
    for cmd in (["powercfg", "/change", "standby-timeout-ac", "0"], ["powercfg", "/change", "hibernate-timeout-ac", "0"],
                ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_BUTTONS", "LIDACTION", "0"],
                ["powercfg", "/setactive", "SCHEME_CURRENT"]):
        try:
            subprocess.run(cmd, capture_output=True)
        except Exception:
            pass
    line("  [OK] Laptop set to never sleep while plugged in (and lid close = do nothing). Keep it CHARGING.")
    bat = REPO / "run_night.bat"
    if not bat.exists() or "daemon.lock" not in bat.read_text(encoding="utf-8", errors="replace"):
        bat.write_text(RUN_NIGHT_BAT, encoding="utf-8")
    if os.name == "nt" and yes("Auto-start ClipFactory after a restart or crash (checks every 10 min)? (recommended)", True):
        if install_autostart(bat):
            subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True)
            line("  [OK] Auto-start is ON (Windows Task Scheduler: 'ClipFactory'). Turn off: schtasks /Change /TN ClipFactory /DISABLE")
            line("  [OK] ClipFactory started in a new window: 'ClipFactory (keep this window open)'.")
            return _night_summary()
        line("  [!] Could not create the auto-start task. Starting it once instead.")
    try:
        try:  # started by Windows itself, so it keeps running after GO / agy closes
            subprocess.Popen(["explorer.exe", str(bat)], cwd=str(REPO))
        except Exception:
            os.startfile(str(bat))  # new console window
    except AttributeError:
        subprocess.Popen(["sh", str(bat)])
    line("  [OK] ClipFactory started in a new window: 'ClipFactory (keep this window open)'.")
    _night_summary()


TASK = "ClipFactory"


def install_autostart(bat: Path) -> bool:
    """Task Scheduler entry: runs run_night.bat every 10 min; IgnoreNew + daemon.lock keep it to one window."""
    ps = ("$a = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument '/c \"{bat}\"' -WorkingDirectory '{repo}';"
          "$t = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10);"
          "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable "
          "-ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew;"
          "Register-ScheduledTask -TaskName '{task}' -Action $a -Trigger $t -Settings $s -Force | Out-Null"
          ).format(bat=str(bat).replace("'", "''"), repo=str(REPO).replace("'", "''"), task=TASK)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def _night_summary():
    try:
        from clipfactory.services import telegram
        telegram.send("ClipFactory is LIVE. It finds and edits clips through the night; posting starts at your first "
                      "slot. Morning report at 08:00. /status anytime, /pause to stop posting.")
    except Exception:
        pass
    line("""
  What happens now:
   - every 30 min: discover -> download -> AI watches the video -> clip -> edit (FX + synced captions) -> schedule
   - every hour: self-heal (retries anything that failed because of internet / crashes)
   - posts go out at your slots (config/config.yaml -> slots), max 10/day per Instagram account
   - 08:00 morning report on Telegram. /pause stops posting anytime.""")


# ---------------------------------------------------------------- 8. cloud posting
def ok_cloud() -> bool:
    return bool(env_get("CRONJOB_API_KEY"))


def do_cloud():
    title("8. Cloud posting: reels go live even when this laptop is OFF (free, no card)")
    line("""  How it works: while the laptop is on, ClipFactory uploads the next ~22 h of reels to Instagram
  (not published yet) and sets a free timer at cron-job.org that presses "publish" at each slot time.
  Note: each timer holds your Instagram posting token, so protect the cron-job.org account (strong
  password + 2-step login in its Settings).""")
    open_url("https://console.cron-job.org/signup", "Create a free account (email only) and log in")
    open_url("https://console.cron-job.org/settings", "Settings -> API -> Create API key -> copy it")
    k = ask("Paste the cron-job.org API key")
    if not k:
        return
    env_set("CRONJOB_API_KEY", k.strip())
    try:
        from clipfactory.services.cronjob import CronJobs
        CronJobs(k.strip())._call("GET", "/jobs")
        line("  [OK] cloud posting is ON. Keep the laptop online for a few minutes once a day; posts then run alone.")
    except Exception as e:
        line(f"  [!] key test failed: {str(e)[:200]}")


# ---------------------------------------------------------------- menu
STEPS = [("Installed + your accounts", ok_update, do_update),
         ("Gemini key", ok_gemini, do_gemini),
         ("YouTube", ok_youtube, do_youtube),
         ("Instagram", ok_instagram, do_instagram),
         ("Telegram bot", ok_telegram, do_telegram),
         ("Creators / videos you may clip", ok_sources, do_sources),
         ("Night mode: go live + start", ok_night, do_night),
         ("Cloud posting (laptop can be OFF)", ok_cloud, do_cloud)]


def status(f) -> str:
    try:
        return "[OK]" if f() else "[  ]"
    except Exception:
        return "[??]"


def print_status():
    for i, (name, ok, _) in enumerate(STEPS, 1):
        line(f"  {i}. {status(ok)} {name}")


def main():
    if "--status" in sys.argv:  # for AI assistants: show what is done, change nothing
        print_status()
        return
    if "--step" in sys.argv:    # run one step: python GO.py --step 4
        STEPS[int(sys.argv[sys.argv.index("--step") + 1]) - 1][2]()
        return
    while True:
        title(f"ClipFactory GO  ·  by Sky Developers  ·  Instagram @mashiya.1237   ({REPO})")
        for i, (name, ok, _) in enumerate(STEPS, 1):
            line(f"  {i}. {status(ok)} {name}")
        line("  A. Do all missing steps in order (recommended)")
        line("  Y. Resume YouTube posting (after the audit is approved)")
        line("  Q. Quit")
        c = ask("Choose", "A").upper()
        try:
            if c == "Q":
                return
            if c == "A":
                for name, ok, do in STEPS:
                    if not ok() or name.startswith("Night"):
                        do()
            elif c == "Y":
                set_youtube_paused(False)
            elif c.isdigit() and 1 <= int(c) <= len(STEPS):
                STEPS[int(c) - 1][2]()
        except KeyboardInterrupt:
            line("\n  (step cancelled)")
        except Exception as e:
            line(f"\n  [!] Error: {e}\n  Run DOCTOR.bat, or open an issue on GitHub (github.com/Ayush1237/clipfactory/issues) with a screenshot.")


if __name__ == "__main__":
    main()
