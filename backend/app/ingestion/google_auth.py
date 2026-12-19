"""Google OAuth token loading and API service construction."""

from __future__ import annotations

import json
from typing import Any

from google.auth.exceptions import RefreshError, TransportError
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


def is_connected(settings: Settings) -> bool:
    """True when a Google token is configured."""
    return bool(settings.google_token_json) or (
        settings.resolve_path(settings.google_token_path).is_file()
    )


def load_credentials(settings: Settings) -> Credentials:
    """Load the token, refreshing it when expired. A token from a file is saved again."""
    if not is_connected(settings):
        raise GoogleAuthError("no Google token found; run `make google-auth`")
    path = settings.resolve_path(settings.google_token_path)
    from_env = settings.google_token_json
    stored = from_env.get_secret_value() if from_env else path.read_text(encoding="utf-8")
    try:
        creds: Credentials = Credentials.from_authorized_user_info(json.loads(stored), SCOPES)
    except ValueError:
        # The parser's message can quote the token, so it is dropped here.
        raise GoogleAuthError("the Google token is not valid; run `make google-auth`") from None
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise GoogleAuthError("Google token cannot be refreshed; run `make google-auth` again")
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        raise GoogleAuthError("Google token was revoked; run `make google-auth` again") from exc
    except TransportError as exc:
        raise ConnectionError("could not reach Google") from exc
    if not from_env:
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
