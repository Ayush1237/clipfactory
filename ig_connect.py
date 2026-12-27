"""Connect Instagram with a Meta SYSTEM-USER token (new Meta flow, token never expires).

Run: double-click IG_CONNECT.bat (or .venv\\Scripts\\python ig_connect.py) inside the ClipFactory folder.
It asks for: the system-user token (once) + each Instagram username/ID, verifies them with the Graph API,
saves secrets\\ig_<account>.json, and switches ClipFactory to graph.facebook.com. Secrets are never printed."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
REPO = next((c for c in (HERE, HERE.parent) if (c / "src" / "clipfactory" / "cli.py").exists()), None)
if REPO is None:
    sys.exit("Keep ig_connect.py in the main ClipFactory folder (next to the src folder).")
sys.path.insert(0, str(REPO / "src"))
import requests  # noqa: E402
import yaml  # noqa: E402

GRAPH = "https://graph.facebook.com/v21.0"
SECRETS = REPO / "secrets"
SECRETS.mkdir(exist_ok=True)


def ask_secret(p):
    """Hidden input: the token is never shown on screen (safe for screenshots)."""
    import getpass
    try:
        return getpass.getpass(f"> {p} (hidden, right-click to paste, then Enter): ").strip().strip('"')
    except Exception:
        return input(f"> {p}: ").strip().strip('"')


def ask(p, d=""):
    v = input(f"> {p}{f' [{d}]' if d else ''}: ").strip().strip('"')
    return v or d


def get(path, token, **params):
    params["access_token"] = token
    r = requests.get(f"{GRAPH}/{path.lstrip('/')}", params=params, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"raw": r.text[:200]}


def discover(token) -> dict[str, str]:
    """username -> instagram account id, from everything this token can see."""
    found = {}
    _, d = get("me/accounts", token, fields="instagram_business_account{id,username}", limit=100)
    for p in d.get("data", []):
        iba = p.get("instagram_business_account") or {}
        if iba.get("username"):
            found[iba["username"].lower()] = iba["id"]
    _, me = get("me", token, fields="id")
    for edge in ("instagram_accounts", "owned_instagram_accounts"):
        _, d = get(f"{me.get('id', 'me')}/{edge}", token, fields="id,username", limit=100)
        for a in d.get("data", []):
            if a.get("username"):
                found[a["username"].lower()] = a["id"]
    return found


def verify(token, ig_id) -> str | None:
    code, d = get(ig_id, token, fields="id,username")
    return d.get("username") if code == 200 and "username" in d else None


def patch_repo():
    cfgp = REPO / "config" / "config.yaml"
    t = cfgp.read_text(encoding="utf-8")
    if "graph.facebook.com" not in t:
        bk = REPO / ".backup" / ("igc-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
        bk.mkdir(parents=True, exist_ok=True)
        (bk / "config.yaml").write_text(t, encoding="utf-8")
        t2 = re.sub(r"(api_host:\s*)https://graph\.instagram\.com", r"\1https://graph.facebook.com", t)
        if t2 == t:
            t2 = t.rstrip() + "\n\ninstagram:\n  api_host: https://graph.facebook.com\n  api_version: v21.0\n"
        cfgp.write_text(t2, encoding="utf-8")
        print("  [OK] ClipFactory now talks to graph.facebook.com (system-user token mode)")
    hk = REPO / "src" / "clipfactory" / "stages" / "housekeeping.py"
    s = hk.read_text(encoding="utf-8")
    if "never_expires" not in s:
        anchor = "        k = f\"ig_refreshed:{acc['id']}\"\n"
        if anchor in s:
            s = s.replace(anchor, anchor + "        try:\n            import json as _j\n"
                          "            from ..util import secrets_dir as _sd\n"
                          "            if _j.loads((_sd(ctx.cfg) / f\"ig_{acc['id']}.json\").read_text()).get(\"never_expires\"):\n"
                          "                continue  # system-user token: never expires, no refresh\n"
                          "        except Exception:\n            pass\n")
            hk.write_text(s, encoding="utf-8")
            print("  [OK] token refresh disabled for never-expiring tokens")


def main():
    print("=" * 64 + "\n  Instagram connect (system-user token)\n" + "=" * 64)
    cfg = yaml.safe_load((REPO / "config" / "config.yaml").read_text(encoding="utf-8")) or {}
    igs = [a for a in cfg.get("accounts", []) if a.get("platform") == "instagram"]
    tf = SECRETS / "suat.txt"
    if tf.exists() and tf.read_text(encoding="utf-8-sig").strip():
        token = tf.read_text(encoding="utf-8-sig").strip()
        print("  Using the token from secrets\\suat.txt")
    else:
        print("  Tip: if pasting doesn't work, put the token in secrets\\suat.txt inside the ClipFactory folder (Notepad) and run again.")
        token = ask_secret("Paste the SYSTEM-USER token")
    if not token:
        sys.exit("No token given.")
    code, me = get("me", token, fields="id,name")
    if code != 200:
        sys.exit(f"[!] Token not valid: {str(me)[:300]}")
    print(f"  [OK] token works (system user: {me.get('name')})")
    seen = discover(token)
    if seen:
        print("  Instagram accounts this token can use: " + ", ".join(f"@{u}" for u in seen))
    for a in igs:
        print(f"\n  Account '{a['id']}':")
        val = ask("Instagram username (or the account ID number from Business settings)")
        if not val:
            continue
        ig_id = val if val.isdigit() else seen.get(val.lstrip("@").lower())
        if not ig_id:
            print("  This token can't see that account yet. Make sure it's CONNECTED in Business settings ->")
            print("  Accounts -> Instagram accounts, and assigned to clipfactory-bot (Full control).")
            ig_id = ask("Or paste its Instagram account ID NUMBER (Accounts -> Instagram accounts -> click it -> ID)")
            if ig_id and not ig_id.isdigit():
                print("  [!] The ID must be a number like 17841400000000000, not the username.")
                continue
        user = verify(token, ig_id) if ig_id else None
        if not user:
            print("  [!] This ID doesn't work with the token. Check the system user has this Instagram account assigned.")
            continue
        code, lim = get(f"{ig_id}/content_publishing_limit", token, fields="quota_usage,config")
        (SECRETS / f"ig_{a['id']}.json").write_text(json.dumps(
            {"token": token, "user_id": ig_id, "username": user, "never_expires": True, "type": "system_user"}))
        print(f"  [OK] {a['id']} = @{user} (id {ig_id})  posting permission: {'OK' if code == 200 else 'CHECK: ' + str(lim)[:150]}")
    patch_repo()
    if (SECRETS / "suat.txt").exists() and any((SECRETS / f"ig_{a['id']}.json").exists() for a in igs):
        (SECRETS / "suat.txt").unlink()
        print("  [OK] removed secrets\\suat.txt (token is saved safely in secrets\\ig_*.json)")
    print("\nDone. Next: open GO.bat -> 5 (Telegram) -> 6 (videos) -> 7 (start).")
    input("Press Enter to close")


if __name__ == "__main__":
    main()
