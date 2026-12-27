"""ClipFactory setup for AI assistants (Antigravity, Claude Code, Codex...) - by Sky Developers.

Every command is NON-INTERACTIVE: it never waits for keyboard input, so an AI agent can run it in a terminal.
Each command prints [OK] / [!] lines and a "NEXT:" line that says what to do after it.
Secrets are saved to .env and secrets/ and are never printed.

    .venv\\Scripts\\python agent_setup.py status              <- start here, run it after every step
    .venv\\Scripts\\python agent_setup.py --help

Full playbook for the agent: AI_SETUP.md (Antigravity: /setup workflow).
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
# ffmpeg / python installed by winget a minute ago are not on this terminal's PATH yet: add their folders
for extra in (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links",):
    if extra.is_dir() and str(extra) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(extra) + os.pathsep + os.environ.get("PATH", "")

VPY = HERE / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if Path(sys.prefix).resolve() == Path(sys.base_prefix).resolve():  # not inside the ClipFactory .venv
    if not VPY.exists():
        sys.exit("[!] ClipFactory is not installed yet.\n"
                 "NEXT: run  cmd /c .\\SETUP.bat /auto   (Mac/Linux: bash setup.sh --auto), then run this again")
    sys.exit(subprocess.call([str(VPY), str(Path(__file__).resolve()), *sys.argv[1:]]))  # re-run with the .venv Python

_spec = importlib.util.spec_from_file_location("go_wizard", HERE / "GO.py")
GO = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GO)  # helpers only; GO.main() is not run
REPO, ENV, SECRETS = GO.REPO, GO.ENV, GO.SECRETS
PY = f"{Path(sys.executable)}"
RUN = (".venv\\Scripts\\python" if os.name == "nt" else ".venv/bin/python") + " agent_setup.py"


def ok(msg):
    print(f"[OK] {msg}", flush=True)


def bad(msg):
    print(f"[!] {msg}", flush=True)


def nxt(msg):
    print(f"NEXT: {msg}", flush=True)


def human(msg):
    print(f"ASK THE USER: {msg}", flush=True)


# ------------------------------------------------------------------ status
CHECKS = [
    ("install", "Install (libraries, ffmpeg, config)", lambda: GO.ok_update(),
     "accounts --instagram 1 --youtube no --timezone Asia/Kolkata   (ask the user first)"),
    ("gemini", "Gemini key", GO.ok_gemini, "gemini <KEY>   (user gets it at https://aistudio.google.com/apikey)"),
    ("telegram", "Telegram bot", GO.ok_telegram, "telegram-token <TOKEN>, then telegram-chat"),
    ("instagram", "Instagram account(s)", GO.ok_instagram, "instagram <ig_main> <TOKEN>   (see AI_SETUP.md step 5)"),
    ("youtube", "YouTube (only if in config)", GO.ok_youtube, "youtube-key <KEY>, youtube-client auto, youtube-login yt_main"),
    ("creators", "Creators/videos allowed to clip", GO.ok_sources, "creator <channel link> --rights clipping_campaign --proof \"...\""),
    ("live", "Live (DRY_RUN=false, running)", GO.ok_night, "go-live   (only after the user agrees)"),
    ("cloud", "Cloud posting (optional)", GO.ok_cloud, "cron <KEY>   (optional, cron-job.org)"),
]


def cmd_status(a):
    res, first = [], None
    for key, name, fn, how in CHECKS:
        try:
            done = bool(fn())
        except Exception:
            done = False
        res.append({"step": key, "name": name, "done": done, "how": how})
        print(f"  [{'OK' if done else '  '}] {name}")
        if not done and first is None and key != "cloud":
            first = (key, how)
    if a.json:
        print(json.dumps(res))
    if first:
        nxt(f"{RUN} {first[1]}")
    else:
        ok("Everything is set up. ClipFactory is live.")


# ------------------------------------------------------------------ install / accounts
def cmd_install_check(a):
    good = True
    if shutil.which("ffmpeg"):
        ok("ffmpeg found")
    else:
        good = False
        bad("ffmpeg not found. Windows: winget install -e --id Gyan.FFmpeg --accept-source-agreements "
            "--accept-package-agreements   (then run this check again; no restart needed)")
    try:
        import cv2, faster_whisper, google.genai, yt_dlp  # noqa: F401
        ok("Python libraries installed")
    except Exception as e:
        good = False
        bad(f"library missing ({e}). Run: cmd /c .\\SETUP.bat /auto")
    if not ENV.exists():
        shutil.copy2(REPO / ".env.example", ENV)
    ok(".env ready")
    nxt(f"{RUN} accounts --instagram <1|2> --youtube <yes|no> --timezone <Area/City>" if good else "fix the [!] lines")


def cmd_accounts(a):
    cfgp = REPO / "config" / "config.yaml"
    if cfgp.exists():
        GO.backup(cfgp)
    shutil.copy2(REPO / "config" / "config.example.yaml", cfgp)
    t = cfgp.read_text(encoding="utf-8")
    if a.instagram == "1":
        t = GO._drop_account(t, "ig_second")
    if a.youtube == "no":
        t = GO._drop_account(t, "yt_main")
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(a.timezone)
        t = re.sub(r"^timezone:\s*\S+", f"timezone: {a.timezone}", t, count=1, flags=re.M)
    except Exception:
        bad(f"'{a.timezone}' is not a time zone name (examples: Asia/Kolkata, Asia/Dubai, America/New_York). "
            "Kept Asia/Kolkata.")
    GO.cfg_write(t)
    if not ENV.exists():
        shutil.copy2(REPO / ".env.example", ENV)
    ids = [x["id"] for x in GO.load_cfg().get("accounts", [])]
    ok(f"config/config.yaml written. Accounts: {', '.join(ids)}. Time zone: {a.timezone}")
    print("     Posting times (slots), page tone (persona) and caption language can be changed later in "
          "config/config.yaml (TUNING.md).")
    nxt(f"{RUN} profile <name> --description \"...\" --keywords \"k1,k2\"   (the user's niche; skip to keep the GTA 6 example)"
        f"  then  {RUN} gemini <KEY>")


def _set_profiles(name: str):
    t = GO.cfg_text()
    t = re.sub(r"^active_profiles:\s*\[[^\]]*\]", f"active_profiles: [{name}]", t, count=1, flags=re.M)
    t = re.sub(r"(#paused\s*)\[[^\]]*\]", rf"\g<1>[{name}]", t)
    t = re.sub(r"^(\s+profiles:\s*)\[[^\]]+\]", rf"\g<1>[{name}]", t, flags=re.M)
    GO.cfg_write(t)


def cmd_profile(a):
    import yaml
    name = re.sub(r"[^a-z0-9_]", "_", a.name.lower()).strip("_") or "my_niche"
    dst = REPO / "config" / "profiles" / f"{name}.yaml"
    base = REPO / "config" / "profiles" / f"{a.base}.yaml"
    data = yaml.safe_load((dst if dst.exists() else base).read_text(encoding="utf-8")) or {}
    data["name"] = name
    if a.description:
        data["description"] = a.description
    if a.keywords:
        kws = [k.strip() for k in a.keywords.split(",") if k.strip()]
        data["keywords"] = kws
        data["moment_hints_keywords"] = [k.lower() for k in kws][:12]
    if a.hashtags:
        tags = [("#" + h.strip().lstrip("#")) for h in a.hashtags.split(",") if h.strip()]
        data["hashtags"] = {"core": tags[:2], "pool": tags[2:]}
    if a.language:
        data["caption_lang"] = a.language
    data["playlist_title"] = a.playlist or data.get("playlist_title") or name.replace("_", " ").title()
    data.setdefault("allowed_channels", [])
    if not dst.exists():
        data["allowed_channels"] = []
    dst.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    _set_profiles(name)
    ok(f"profile '{name}' saved (config/profiles/{name}.yaml) and set for every account")
    nxt(f"{RUN} gemini <KEY>")


# ------------------------------------------------------------------ keys
def cmd_gemini(a):
    key = a.key.strip()
    code, d = GO.http_get("https://generativelanguage.googleapis.com/v1beta/models", key=key, pageSize=1)
    if code in (400, 401, 403):
        msg = str((d.get("error") or {}).get("message", d))[:160]
        bad(f"Google rejected this Gemini key: {msg}")
        print("     Fix: copy the whole key again from https://aistudio.google.com/apikey (or create a new one). Not saved.")
        return
    GO.env_set("GEMINI_API_KEY", key)
    if code == 200:
        ok("Gemini key works and is saved")
    else:
        bad(f"Couldn't reach Google right now (HTTP {code}). The key is saved; ClipFactory checks it again later.")
    nxt(f"{RUN} telegram-token <TOKEN>   (user: https://t.me/BotFather -> /newbot)")


def cmd_telegram_token(a):
    tok = a.token.strip()
    code, me = GO.http_get(f"https://api.telegram.org/bot{tok}/getMe")
    if code != 200 or not me.get("ok"):
        bad("That bot token is not valid. Ask the user to copy the whole token from BotFather (looks like 123456:ABC...).")
        return
    GO.env_set("TELEGRAM_BOT_TOKEN", tok)
    uname = me["result"]["username"]
    ok(f"bot @{uname} saved")
    human(f"Open https://t.me/{uname} and press START (or send 'hi'). Tell me when done.")
    nxt(f"{RUN} telegram-chat   (waits up to 3 minutes for that message)")


def cmd_telegram_chat(a):
    tok = GO.env_get("TELEGRAM_BOT_TOKEN")
    if not tok:
        bad("no bot token yet")
        nxt(f"{RUN} telegram-token <TOKEN>")
        return
    print("  waiting for the user's message to the bot...", flush=True)
    chat, end = None, time.time() + a.wait
    while time.time() < end and not chat:
        _, up = GO.http_get(f"https://api.telegram.org/bot{tok}/getUpdates")
        for u in up.get("result", []):
            m = u.get("message") or {}
            if m.get("chat", {}).get("id"):
                chat = str(m["chat"]["id"])
        if not chat:
            time.sleep(4)
    if not chat:
        bad("No message arrived. Ask the user to open the bot, press START and send 'hi', then run this again.")
        return
    GO.env_set("TELEGRAM_OWNER_CHAT_ID", chat)
    import requests
    requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=30,
                  data={"chat_id": chat, "text": "ClipFactory (by Sky Developers) connected. Send /status anytime."})
    ok("Telegram connected (the user got a message)")
    nxt(f"{RUN} instagram ig_main <TOKEN>   (see AI_SETUP.md step 5 for how the user gets the token)")


def cmd_instagram(a):
    accs = [x["id"] for x in GO.accounts("instagram")]
    if a.account not in accs:
        bad(f"'{a.account}' is not an Instagram account in config/config.yaml. Use one of: {', '.join(accs) or '(none)'}")
        return
    tok = a.token.strip()
    code, me = GO.http_get("https://graph.instagram.com/me", fields="user_id,username,account_type", access_token=tok)
    if code != 200 or "error" in me:
        msg = str(me.get("error", {}).get("message", me))[:200]
        bad(f"Instagram rejected the token: {msg}")
        print("     Usual causes: token copied incompletely; account not Professional (Creator/Business); "
              "tester invite not accepted; token generated for a different account.")
        return
    f = SECRETS / f"ig_{a.account}.json"
    GO.backup(f)
    f.write_text(json.dumps({"token": tok, "user_id": me.get("user_id") or me.get("id"), "username": me.get("username"),
                             "expires_at": (datetime.now(timezone.utc) + timedelta(days=60)).isoformat()}))
    ok(f"{a.account} = @{me.get('username')} ({me.get('account_type', '?')})")
    try:
        from clipfactory.services.instagram import IG
        acc = next(x for x in GO.accounts("instagram") if x["id"] == a.account)
        used, total = IG(GO.ctx(), acc).publishing_limit()
        ok(f"posting permission works ({used}/{total} posts used in the last 24 h)")
    except Exception as e:
        bad(f"posting permission check failed: {str(e)[:200]}  -> add permission instagram_business_content_publish "
            "in the Meta app, generate a new token, run this again")
    rest = [x for x in accs if not (SECRETS / f"ig_{x}.json").exists()]
    nxt(f"{RUN} instagram {rest[0]} <TOKEN>   (use an incognito window for the 2nd account)" if rest else
        (f"{RUN} youtube-key <KEY>" if GO.accounts("youtube") else f"{RUN} creator <channel link> --rights ... --proof ..."))


def cmd_youtube_key(a):
    code, d = GO.http_get("https://www.googleapis.com/youtube/v3/channels", part="id",
                          id="UC_x5XG1OV2P6uZZ5FSM9Ttw", key=a.key.strip())
    if code != 200:
        msg = str((d.get("error") or {}).get("message", d))[:160]
        bad(f"YouTube API key test failed: {msg}")
        print("     Fix: 'not valid' -> copy the whole key again. 'not been used / disabled' -> click Enable on "
              "https://console.cloud.google.com/apis/library/youtube.googleapis.com (same project), wait 1 min, retry.")
        return
    GO.env_set("YT_API_KEY", a.key.strip())
    ok("YouTube API key works and is saved")
    nxt(f"{RUN} youtube-client auto   (after the user downloaded the Desktop OAuth client JSON)")


def cmd_youtube_client(a):
    src = a.path
    if src == "auto":
        found = sorted(glob.glob(str(Path.home() / "Downloads" / "client_secret*.json")), key=os.path.getmtime)
        src = found[-1] if found else ""
    if not src or not Path(src).exists():
        bad("No client_secret*.json found in Downloads. Ask the user to download it (Google Auth Platform -> Clients -> "
            "Desktop app -> Download JSON), or pass the full path.")
        return
    try:
        json.loads(Path(src).read_text(encoding="utf-8"))["installed"]
    except Exception:
        bad("That JSON is not a *Desktop app* OAuth client. Create a client of type 'Desktop app'.")
        return
    shutil.copy2(src, SECRETS / "google_client.json")
    ok("saved secrets/google_client.json")
    nxt(f"{RUN} youtube-login yt_main   (opens the browser; the user logs in with the channel's Google account)")


def cmd_youtube_login(a):
    client = SECRETS / "google_client.json"
    if not client.exists():
        bad("secrets/google_client.json missing")
        nxt(f"{RUN} youtube-client auto")
        return
    from google_auth_oauthlib.flow import InstalledAppFlow
    from clipfactory.services.youtube import SCOPES, save_oauth_token
    human("A browser tab opens: choose the Google account of the YouTube CHANNEL. If Google says 'hasn't verified "
          "this app': Advanced -> Go to ClipFactory (unsafe) -> Continue. (If no tab opens, open the URL printed below.)")
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
        creds = flow.run_local_server(port=0, access_type="offline", prompt="consent", timeout_seconds=a.wait)
        save_oauth_token(GO.load_cfg(), a.account, creds)
        from googleapiclient.discovery import build
        ch = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
            part="snippet", mine=True).execute().get("items", [])
        ok(f"{a.account} connected to channel: {ch[0]['snippet']['title'] if ch else '(this Google account has no channel!)'}")
    except Exception as e:
        bad(f"login not finished ({str(e)[:150]}). Run this command again and finish the login within {a.wait // 60} min.")
        return
    GO.set_youtube_paused(True)
    print("     YouTube posting is PAUSED until Google approves the API audit (new projects can only upload private videos).")
    human("Submit the audit form when you can: https://support.google.com/youtube/contact/yt_api_form . "
          "After approval run: agent_setup.py youtube-pause off")
    nxt(f"{RUN} creator <channel link> --rights ... --proof ...")


def cmd_youtube_pause(a):
    GO.set_youtube_paused(a.state == "on")


# ------------------------------------------------------------------ creators / videos
def _profile(a) -> str:
    cfg = GO.load_cfg()
    p = a.profile or (cfg.get("active_profiles") or ["gta6"])[0]
    if p not in cfg["profiles"]:
        sys.exit(f"[!] unknown profile '{p}'. Existing: {', '.join(cfg['profiles'])}")
    return p


def cmd_creator(a):
    import yaml
    prof = _profile(a)
    cid, name = GO.resolve_channel(a.url)
    if not cid:
        bad("Couldn't find that channel. Use the full link, e.g. https://www.youtube.com/@name")
        return
    pfile = REPO / "config" / "profiles" / f"{prof}.yaml"
    data = yaml.safe_load(pfile.read_text(encoding="utf-8")) or {}
    allowed = data.get("allowed_channels") or []
    if any(c.get("channel_id") == cid for c in allowed):
        ok(f"already allowed: {name}")
        return
    allowed.append({"channel_id": cid, "name": name or cid, "rights_basis": a.rights, "proof": a.proof,
                    "live": not a.no_live})
    GO.backup(pfile)
    data["allowed_channels"] = allowed
    pfile.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    ok(f"added {name} ({a.rights}) to profile {prof}")
    nxt(f"more creators, or {RUN} go-live   (only after the user agrees)")


def cmd_video(a):
    prof = _profile(a)
    r = subprocess.run([PY, "-m", "clipfactory.cli", "add-url", a.url, "--profile", prof, "--rights", a.rights,
                        "--note", a.proof], cwd=str(REPO), capture_output=True, text=True)
    print((r.stdout + r.stderr).strip()[-600:])
    ok("video queued") if r.returncode == 0 else bad("could not queue the video (see above)")


# ------------------------------------------------------------------ go live
def cmd_go_live(a):
    missing = [n for n, f in (("Instagram", GO.ok_instagram), ("Gemini", GO.ok_gemini), ("creators/videos", GO.ok_sources))
               if not f()]
    if missing and not a.force:
        bad(f"Not ready: {', '.join(missing)}. Finish those first (or add --force).")
        return
    GO.env_set("DRY_RUN", "false")
    t = GO.cfg_text()
    t = re.sub(r"(\napproval:[^\n]*\n[ \t]+enabled:[ \t]*)\w+", r"\g<1>" + ("true" if a.approve == "on" else "false"), t)
    t = re.sub(r"(\nreview:[^\n]*\n(?:[ \t]+.*\n)*?[ \t]+min_score:[ \t]*)[\d.]+", r"\g<1>7", t)
    GO.cfg_write(t)
    ok(f"DRY_RUN=false (posting ON), approval {'ON: the user taps ✅ in Telegram per reel' if a.approve == 'on' else 'OFF'}")
    if os.name == "nt":
        for c in (["powercfg", "/change", "standby-timeout-ac", "0"], ["powercfg", "/change", "hibernate-timeout-ac", "0"],
                  ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_BUTTONS", "LIDACTION", "0"],
                  ["powercfg", "/setactive", "SCHEME_CURRENT"]):
            subprocess.run(c, capture_output=True)
        ok("PC will not sleep while plugged in")
    if a.start == "no":
        nxt("start later: double-click run_night.bat")
        return
    bat = REPO / ("run_night.bat" if os.name == "nt" else "deploy/start_mac.sh")
    if os.name == "nt" and a.autostart == "yes" and GO.install_autostart(bat):
        subprocess.run(["schtasks", "/Run", "/TN", GO.TASK], capture_output=True)
        ok("auto-start ON (Task Scheduler 'ClipFactory', restarts it after reboot/crash within 10 min)")
    elif os.name == "nt":
        subprocess.Popen(["explorer.exe", str(bat)], cwd=str(REPO))
    else:
        subprocess.Popen(["sh", str(bat)], cwd=str(REPO), start_new_session=True)
    ok("ClipFactory started in its own window: 'ClipFactory (keep this window open)'")
    try:
        from clipfactory.services import telegram
        telegram.send("ClipFactory is LIVE. Posting starts at your first slot. Morning report 08:00. "
                      "/status anytime, /pause to stop posting.")
    except Exception:
        pass
    nxt(f"optional: {RUN} cron <KEY> (posts while the laptop is off). Then give the user the hand-over message (AI_SETUP.md step 9).")


def cmd_cron(a):
    try:
        from clipfactory.services.cronjob import CronJobs
        CronJobs(a.key.strip())._call("GET", "/jobs")
    except Exception as e:
        bad(f"cron-job.org key test failed: {str(e)[:200]}")
        return
    GO.env_set("CRONJOB_API_KEY", a.key.strip())
    ok("cloud posting ON (reels post at their slots even when the laptop is off)")


def cmd_doctor(a):
    r = subprocess.run([PY, "-m", "clipfactory.cli", "doctor", "--fix"], cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    print((r.stdout + r.stderr).strip()[-3000:])


# ------------------------------------------------------------------ cli
def main():
    ap = argparse.ArgumentParser(prog="agent_setup.py", description="Non-interactive ClipFactory setup for AI agents.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="checklist + the next command"); s.add_argument("--json", action="store_true")
    sub.add_parser("install-check", help="ffmpeg + libraries")
    s = sub.add_parser("accounts", help="write config/config.yaml")
    s.add_argument("--instagram", choices=["1", "2"], required=True)
    s.add_argument("--youtube", choices=["yes", "no"], required=True)
    s.add_argument("--timezone", default="Asia/Kolkata")
    s = sub.add_parser("profile", help="create/update the niche profile and use it for every account")
    s.add_argument("name"); s.add_argument("--description", default=""); s.add_argument("--keywords", default="")
    s.add_argument("--hashtags", default=""); s.add_argument("--language", choices=["hinglish", "hindi", "english", "source", "none"])
    s.add_argument("--playlist", default=""); s.add_argument("--base", default="funny_clips", choices=["funny_clips", "gta6"])
    s = sub.add_parser("gemini"); s.add_argument("key")
    s = sub.add_parser("telegram-token"); s.add_argument("token")
    s = sub.add_parser("telegram-chat"); s.add_argument("--wait", type=int, default=180)
    s = sub.add_parser("instagram"); s.add_argument("account"); s.add_argument("token")
    s = sub.add_parser("youtube-key"); s.add_argument("key")
    s = sub.add_parser("youtube-client"); s.add_argument("path", nargs="?", default="auto")
    s = sub.add_parser("youtube-login"); s.add_argument("account", nargs="?", default="yt_main")
    s.add_argument("--wait", type=int, default=300)
    s = sub.add_parser("youtube-pause"); s.add_argument("state", choices=["on", "off"])
    for n in ("creator", "video"):
        s = sub.add_parser(n); s.add_argument("url")
        s.add_argument("--rights", required=True, choices=["clipping_campaign", "permission", "own", "cc_by"])
        s.add_argument("--proof", default=""); s.add_argument("--profile")
        if n == "creator":
            s.add_argument("--no-live", action="store_true")
    s = sub.add_parser("go-live")
    s.add_argument("--approve", choices=["on", "off"], default="on")
    s.add_argument("--autostart", choices=["yes", "no"], default="yes")
    s.add_argument("--start", choices=["yes", "no"], default="yes")
    s.add_argument("--force", action="store_true")
    s = sub.add_parser("cron"); s.add_argument("key")
    sub.add_parser("doctor")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
