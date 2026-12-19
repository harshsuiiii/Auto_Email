"""Run the Google OAuth installed-app flow and store the token locally.

Usage: python -m scripts.google_auth
"""

from __future__ import annotations

import sys

from google_auth_oauthlib.flow import InstalledAppFlow

from app.config import get_settings
from app.ingestion.google_auth import SCOPES


def main() -> None:
    """Open a browser for consent, then write the token file."""
    settings = get_settings()
    secrets_path = settings.resolve_path(settings.google_oauth_client_secrets_path)
    token_path = settings.resolve_path(settings.google_token_path)
    if not secrets_path.is_file():
        sys.exit(f"OAuth client file not found: {secrets_path}\nSee 'Connect Google' in README.md.")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), SCOPES)
    credentials = flow.run_local_server(port=0)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(credentials.to_json(), encoding="utf-8")
    sys.stdout.write(f"Token saved to {token_path}. Keep it private; it is git-ignored.\n")


if __name__ == "__main__":
    main()
