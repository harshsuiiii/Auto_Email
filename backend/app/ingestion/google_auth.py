"""Google OAuth token loading and API service construction."""

from __future__ import annotations

from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.config import Settings

# gmail.modify is the narrowest scope that can label messages and save drafts. It also
# permits sending, which is why `GmailClient` is the only module that touches the Gmail
# service and exposes no such method (enforced by tests/test_security_invariants.py).
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/calendar.events",
]


class GoogleAuthError(Exception):
    """No usable Google credentials; the user has to run the OAuth flow."""


def load_credentials(settings: Settings) -> Credentials:
    """Load the stored token, refreshing and re-saving it when expired."""
    path = settings.resolve_path(settings.google_token_path)
    if not path.is_file():
        raise GoogleAuthError("no Google token found; run `make google-auth`")
    creds: Credentials = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise GoogleAuthError("Google token cannot be refreshed; run `make google-auth` again")
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        raise GoogleAuthError("Google token was revoked; run `make google-auth` again") from exc
    path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def build_service(settings: Settings, name: str, version: str) -> Any:
    """Build a Google API client, e.g. ("gmail", "v1")."""
    return build(
        name,
        version,
        credentials=load_credentials(settings),
        cache_discovery=False,
        static_discovery=True,
    )
