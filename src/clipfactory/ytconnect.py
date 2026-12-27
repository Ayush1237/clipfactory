"""Connect YouTube from the phone (no laptop): Google's "TVs and limited input devices" login.

One-time: in Google Cloud (your ClipFactory project) create an OAuth client of type "TVs and Limited Input devices",
download its JSON and send that file to the bot. Then /youtube: the bot shows a code, you open google.com/device on
the phone, sign in with the account that owns the channel, enter the code and Allow. Done: the token is saved in
secrets\\ like the laptop login. YouTube Analytics isn't available through this login (public stats still are).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from . import db
from .services.youtube import save_oauth_token, secrets_dir

CLIENT = "youtube_device_client.json"
DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# Google allows only these two YouTube scopes in the device flow; "youtube" covers uploads, thumbnails, titles,
# privacy and deletes (posting a first comment needs youtube.force-ssl, so that one extra is skipped)
SCOPES = ["https://www.googleapis.com/auth/youtube"]


def client_path(ctx) -> Path:
    return secrets_dir(ctx.cfg) / CLIENT


def save_client(ctx, raw: bytes) -> str | None:
    """Store the downloaded OAuth client JSON. Returns a problem text or None."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except Exception:
        return "That isn't a Google OAuth client JSON file."
    c = d.get("installed") or d.get("web") or d
    if not c.get("client_id") or not c.get("client_secret"):
        return "That JSON has no client_id / client_secret. Download it from Google Cloud > Credentials."
    p = client_path(ctx)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"client_id": c["client_id"], "client_secret": c["client_secret"]}), encoding="utf-8")
    return None


def account(ctx) -> dict | None:
    return next((a for a in ctx.cfg.get("accounts", []) if a.get("platform") == "youtube"), None)


def start(ctx) -> dict:
    """Ask Google for a code. Returns {user_code, verification_url, device_code, interval, expires_at}."""
    c = json.loads(client_path(ctx).read_text(encoding="utf-8"))
    r = requests.post(DEVICE_URL, data={"client_id": c["client_id"], "scope": " ".join(SCOPES)}, timeout=30)
    d = r.json()
    if "user_code" not in d:
        err = d.get("error_description") or d.get("error") or r.text[:200]
        if "invalid_client" in str(err) or "Invalid client type" in str(err):
            err += " (the OAuth client must be of type 'TVs and Limited Input devices')"
        raise RuntimeError(err)
    st = {"device_code": d["device_code"], "user_code": d["user_code"],
          "verification_url": d.get("verification_url") or d.get("verification_uri") or "https://www.google.com/device",
          "interval": int(d.get("interval") or 5), "expires_at": time.time() + int(d.get("expires_in") or 1800)}
    db.kv_set(ctx.db, "ytdev", json.dumps(st))
    return st


def poll(ctx, st: dict, acc: dict, sleep=time.sleep) -> str:
    """Wait until the owner approved on the phone; save the token. Returns a message for the owner."""
    from google.oauth2.credentials import Credentials
    c = json.loads(client_path(ctx).read_text(encoding="utf-8"))
    wait = st["interval"]
    while time.time() < st["expires_at"]:
        sleep(wait)
        d = requests.post(TOKEN_URL, data={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                           "device_code": st["device_code"],
                                           "grant_type": "urn:ietf:params:oauth:grant-type:device_code"},
                          timeout=30).json()
        if d.get("access_token"):
            creds = Credentials(token=d["access_token"], refresh_token=d.get("refresh_token"), token_uri=TOKEN_URL,
                                client_id=c["client_id"], client_secret=c["client_secret"],
                                scopes=str(d.get("scope") or " ".join(SCOPES)).split())
            save_oauth_token(ctx.cfg, acc["id"], creds)
            db.kv_set(ctx.db, "ytdev", "")
            try:
                from .services.youtube import YTChannel
                items = YTChannel(ctx, acc).yt.channels().list(part="snippet", mine=True).execute().get("items", [])
                if not items:
                    return ("✅ YouTube login saved, but this Google account has no YouTube channel yet. Send /channel: "
                            "I'll make names, logo, banner and About text, and walk you through creating it.")
                return f"✅ YouTube connected: {items[0]['snippet']['title']}. Shorts and long videos can now upload."
            except Exception as e:
                return f"✅ YouTube login saved (couldn't read the channel name yet: {str(e)[:120]})"
        err = d.get("error")
        if err == "slow_down":
            wait += 5
        elif err == "access_denied":
            return "❌ You tapped Deny. Send /youtube to try again."
        elif err not in ("authorization_pending", None):
            return f"❌ Google said: {d.get('error_description') or err}"
    return "⌛ The code expired. Send /youtube for a new one."
