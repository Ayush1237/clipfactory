"""Save / upgrade an Instagram token for an account (Instagram API with Instagram Login).

  python scripts/ig_token.py ig_main <SHORT_OR_LONG_TOKEN> [--app-secret XXX]

With --app-secret, a short-lived token is exchanged for a 60-day long-lived one.
The system refreshes it weekly afterwards (housekeeping)."""
import argparse
import sys
from datetime import timedelta

import requests

sys.path.insert(0, "src")
from clipfactory.config import load_config  # noqa: E402
from clipfactory.util import iso, secrets_dir, utcnow, write_json  # noqa: E402

HOST = "https://graph.instagram.com"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("account_id")
    ap.add_argument("token")
    ap.add_argument("--app-secret")
    a = ap.parse_args()
    cfg = load_config()
    token, expires_in = a.token, 5184000  # dashboard "Generate access tokens" tokens are long-lived (60 days)
    if a.app_secret:
        r = requests.get(f"{HOST}/access_token", params={"grant_type": "ig_exchange_token",
                                                         "client_secret": a.app_secret, "access_token": token}, timeout=30).json()
        if "access_token" not in r:
            sys.exit(f"exchange failed: {r}")
        token, expires_in = r["access_token"], int(r.get("expires_in", 5184000))
    me = requests.get(f"{HOST}/me", params={"fields": "user_id,username", "access_token": token}, timeout=30).json()
    if "user_id" not in me and "id" not in me:
        sys.exit(f"token check failed: {me}")
    uid = me.get("user_id") or me["id"]
    out = secrets_dir(cfg) / f"ig_{a.account_id}.json"
    write_json(out, {"token": token, "user_id": uid, "username": me.get("username"),
                     "expires_at": iso(utcnow() + timedelta(seconds=expires_in))})
    print(f"saved {out} for @{me.get('username')} (user_id {uid})")


if __name__ == "__main__":
    main()
