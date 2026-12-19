"""Single-admin login: password check, signed session token, login rate limit."""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import bcrypt
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.logger import EventType
from app.config import Settings
from app.db.models import AuditEvent

SESSION_COOKIE = "mailpilot_session"
CSRF_HEADER = "X-CSRF-Token"
_MIN_SECRET_LENGTH = 32
# The published default from .env.example, accepted only in dev.
DEV_PASSWORD_HASH = "$2b$12$6Y3Z2yo3AcyXp6Xg/f/4bOjBfIj/B4eIVG61XAbnJLn8DvfBpHoIC"  # noqa: S105
_DEV_SECRET_PREFIX = "change-me"  # noqa: S105
# Checked when the username is wrong, so both failures take the same time.
_DUMMY_HASH = bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt())


class InsecureConfigError(Exception):
    """The login settings are not safe to serve with."""


@dataclass(frozen=True)
class UserSession:
    """Contents of a valid session cookie."""

    username: str
    csrf_token: str


def check_auth_config(settings: Settings) -> None:
    """Refuse to start without a password hash and a strong session secret."""
    secret = settings.session_secret.get_secret_value()
    password_hash = settings.admin_password_hash.get_secret_value()
    if len(secret) < _MIN_SECRET_LENGTH:
        raise InsecureConfigError(
            f"SESSION_SECRET must be at least {_MIN_SECRET_LENGTH} random characters"
        )
    if not password_hash.startswith("$2"):
        raise InsecureConfigError("ADMIN_PASSWORD_HASH is missing; run `make hash-password`")
    if not settings.is_dev and (
        secret.startswith(_DEV_SECRET_PREFIX) or password_hash == DEV_PASSWORD_HASH
    ):
        raise InsecureConfigError("replace the default SESSION_SECRET and ADMIN_PASSWORD_HASH")


def verify_login(username: str, password: str, settings: Settings) -> bool:
    """Check the credentials without revealing which part was wrong."""
    known_user = hmac.compare_digest(username.encode(), settings.admin_username.encode())
    stored = settings.admin_password_hash.get_secret_value().encode()
    try:
        matches = bcrypt.checkpw(password.encode(), stored if known_user else _DUMMY_HASH)
    except ValueError:  # malformed hash, or a password longer than bcrypt accepts
        return False
    return known_user and matches


def _serializer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret.get_secret_value(), salt="session")


def create_session(username: str, settings: Settings) -> tuple[str, UserSession]:
    """Return a signed cookie value and the session it contains."""
    session = UserSession(username, secrets.token_urlsafe(32))
    token = _serializer(settings).dumps({"u": session.username, "c": session.csrf_token})
    return str(token), session


def read_session(token: str, settings: Settings) -> UserSession | None:
    """Validate a cookie value: signature, age, and that the user still exists."""
    try:
        data = _serializer(settings).loads(token, max_age=settings.session_max_age_seconds)
        session = UserSession(data["u"], data["c"])
    except (BadData, KeyError, TypeError):
        return None
    return session if session.username == settings.admin_username else None


def csrf_matches(session: UserSession, header: str | None) -> bool:
    """Compare the request header with the token sealed inside the session."""
    return header is not None and hmac.compare_digest(header.encode(), session.csrf_token.encode())


def login_blocked(db: Session, client_ip: str, settings: Settings) -> bool:
    """True when this client has used up its failed attempts (counted in the audit log)."""
    since = datetime.now(UTC) - timedelta(seconds=settings.login_rate_limit_window_seconds)
    failures = db.scalar(
        select(func.count(AuditEvent.id)).where(
            AuditEvent.event_type == EventType.AUTH_LOGIN_FAILED,
            AuditEvent.occurred_at > since,
            AuditEvent.details["ip"].astext == client_ip,
        )
    )
    return (failures or 0) >= settings.login_rate_limit_attempts
