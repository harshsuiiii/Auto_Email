"""Tell the operator when MailPilot has stopped working.

Alerts are worked out from the current state, so they disappear when the problem is
solved. The dashboard shows all of them. The worker also posts new ones to the webhook in
ALERT_WEBHOOK_URL, except its own absence, which only the API or a monitor can notice.
Messages hold counts and error names, never email content.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import ActionStatus, AuditActor, EmailStatus
from app.db.models import Email, ProposedAction, SyncState

logger = logging.getLogger(__name__)
# At INFO httpx logs whole URLs, and a webhook URL is a secret.
logging.getLogger("httpx").setLevel(logging.WARNING)

_HEARTBEAT = "worker_heartbeat"
_POLL_FAILURE = "gmail_poll_failure"
_MAX_ERROR_CHARS = 100


class AlertKind(StrEnum):
    """What is wrong."""

    WORKER_SILENT = "worker_silent"
    GMAIL_FAILING = "gmail_failing"
    ACTIONS_FAILED = "actions_failed"
    EMAILS_FAILED = "emails_failed"


@dataclass(frozen=True)
class Alert:
    """One current problem. `latest` moves forward when it happens again."""

    kind: AlertKind
    message: str
    since: datetime | None
    latest: datetime | None


def record_heartbeat(session: Session) -> None:
    """Note that the scheduler, the queue and the worker are all running."""
    _put(session, _HEARTBEAT, datetime.now(UTC).isoformat())
    session.commit()


def worker_is_alive(session: Session, settings: Settings) -> bool:
    """True when the worker reported recently."""
    seen = _get(session, _HEARTBEAT)
    limit = timedelta(minutes=settings.alert_after_minutes)
    return seen is not None and datetime.now(UTC) - datetime.fromisoformat(seen) <= limit


def record_poll_success(session: Session) -> None:
    """Forget an earlier polling problem."""
    session.execute(delete(SyncState).where(SyncState.key == _POLL_FAILURE))
    session.commit()


def record_poll_failure(session: Session, error: str, *, needs_action: bool) -> None:
    """Remember since when polling fails. `needs_action` means waiting will not fix it."""
    stored = _get(session, _POLL_FAILURE)
    since = json.loads(stored)["since"] if stored else datetime.now(UTC).isoformat()
    value = {"since": since, "error": error[:_MAX_ERROR_CHARS], "now": needs_action}
    _put(session, _POLL_FAILURE, json.dumps(value, ensure_ascii=False))
    session.commit()


def current_alerts(session: Session, settings: Settings) -> list[Alert]:
    """Everything that is wrong right now."""
    alerts: list[Alert] = []
    if not worker_is_alive(session, settings):
        seen = _get(session, _HEARTBEAT)
        since = datetime.fromisoformat(seen) if seen else None
        message = "The background worker is not running. No email is read and no action runs."
        alerts.append(Alert(AlertKind.WORKER_SILENT, message, since, since))

    stored = _get(session, _POLL_FAILURE)
    if stored:
        failure = json.loads(stored)
        since = datetime.fromisoformat(failure["since"])
        waited = datetime.now(UTC) - since
        if failure["now"] or waited >= timedelta(minutes=settings.alert_after_minutes):
            message = f"New email cannot be read from Gmail: {failure['error']}."
            alerts.append(Alert(AlertKind.GMAIL_FAILING, message, since, since))

    count, first, last = session.execute(
        select(
            func.count(), func.min(ProposedAction.updated_at), func.max(ProposedAction.updated_at)
        ).where(ProposedAction.status == ActionStatus.FAILED)
    ).one()
    if count:
        noun = "action" if count == 1 else "actions"
        message = f"{count} {noun} failed. Retry or reject from the queue."
        alerts.append(Alert(AlertKind.ACTIONS_FAILED, message, first, last))

    count, first, last = session.execute(
        select(func.count(), func.min(Email.updated_at), func.max(Email.updated_at)).where(
            Email.status == EmailStatus.FAILED, Email.needs_review
        )
    ).one()
    if count:
        noun = "email" if count == 1 else "emails"
        message = f"{count} {noun} could not be processed. Open them from the queue."
        alerts.append(Alert(AlertKind.EMAILS_FAILED, message, first, last))
    return alerts


def send_new_alerts(session: Session, settings: Settings) -> int:
    """Post problems that are new since the last message of their kind. Returns how many.

    Each kind is sent at most once per ALERT_COOLDOWN_MINUTES, so an outage that fails a
    hundred emails does not cause a hundred messages. A failed delivery is tried again.
    """
    if settings.alert_webhook_url is None:
        return 0
    sent = 0
    for alert in current_alerts(session, settings):
        if alert.latest is None or alert.kind is AlertKind.WORKER_SILENT:
            continue
        key = f"alert_sent:{alert.kind.value}"
        stored = _get(session, key)
        now = datetime.now(UTC)
        if stored:
            previous = json.loads(stored)
            cooldown = timedelta(minutes=settings.alert_cooldown_minutes)
            if (
                alert.latest <= datetime.fromisoformat(previous["latest"])
                or now - datetime.fromisoformat(previous["sent"]) < cooldown
            ):
                continue
        try:
            httpx.post(
                settings.alert_webhook_url.get_secret_value(),
                json={"text": f"MailPilot: {alert.message}"},
                timeout=10,
            ).raise_for_status()
        except httpx.HTTPError as exc:  # its text contains the URL, so only log the type
            logger.warning("could not deliver an alert: %s", type(exc).__name__)
            continue
        value = {"latest": alert.latest.isoformat(), "sent": now.isoformat()}
        _put(session, key, json.dumps(value))
        record_event(
            session,
            actor=AuditActor.SYSTEM,
            event_type=EventType.ALERT_SENT,
            details={"kind": alert.kind.value},
        )
        session.commit()
        sent += 1
    return sent


def _get(session: Session, key: str) -> str | None:
    return session.scalar(select(SyncState.value).where(SyncState.key == key))


def _put(session: Session, key: str, value: str) -> None:
    query = insert(SyncState).values(key=key, value=value)
    session.execute(
        query.on_conflict_do_update(
            index_elements=[SyncState.key], set_={"value": value, "updated_at": func.now()}
        )
    )
