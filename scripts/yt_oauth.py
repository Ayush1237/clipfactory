"""One-time YouTube login per channel.  Usage: python scripts/yt_oauth.py yt_main
Needs secrets/google_client.json (OAuth client, type Desktop app). Opens a browser; log in with the channel's account."""
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

sys.path.insert(0, "src")
from clipfactory.config import load_config  # noqa: E402
from clipfactory.services.youtube import SCOPES, client_secrets_path, save_oauth_token  # noqa: E402


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/yt_oauth.py <account_id>")
    cfg = load_config()
    secrets = client_secrets_path(cfg)
    if not secrets.exists():
        sys.exit(f"missing {secrets}: download your OAuth client JSON (Desktop app) there")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    print("saved", save_oauth_token(cfg, sys.argv[1], creds))


if __name__ == "__main__":
    main()
