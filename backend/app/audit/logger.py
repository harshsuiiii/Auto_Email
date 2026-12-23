"""The single writer of the append-only audit log."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.db.enums import AuditActor
from app.db.models import AuditEvent

logger = logging.getLogger(__name__)


class EventType:
    """Canonical audit event names."""

    EMAIL_INGESTED = "email.ingested"
    EMAIL_DUPLICATE = "email.duplicate_skipped"
    EMAIL_PROCESSING = "email.processing"
    EMAIL_CLASSIFIED = "email.classified"
    EMAIL_FAILED = "email.failed"
    EMAIL_REPROCESS = "email.reprocess_requested"
    EMAIL_REVIEWED = "email.reviewed"
    EMAIL_BODY_PURGED = "email.body_purged"
    INJECTION_FLAGGED = "injection.flagged"
    EVIDENCE_REJECTED = "evidence.rejected"
    ACTION_PROPOSED = "action.proposed"
    ACTION_DUPLICATE = "action.duplicate_skipped"
    POLICY_DECIDED = "policy.decided"
    ACTION_APPROVED = "action.approved"
    ACTION_EDITED = "action.edited"
    ACTION_REJECTED = "action.rejected"
    ACTION_EXECUTING = "action.executing"
    ACTION_EXECUTED = "action.executed"
    ACTION_ATTEMPT_FAILED = "action.attempt_failed"
    ACTION_FAILED = "action.failed"
    ACTION_RETRY = "action.retry_requested"
    ACTION_UNDONE = "action.undone"
    ACTION_UNDO_FAILED = "action.undo_failed"
    ALERT_SENT = "alert.sent"
    AUTH_LOGIN = "auth.login"
    AUTH_LOGIN_FAILED = "auth.login_failed"
    AUTH_LOGOUT = "auth.logout"


def record_event(
    session: Session,
    *,
    actor: AuditActor,
    event_type: str,
    email_id: uuid.UUID | None = None,
    proposed_action_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append an audit event in the caller's transaction and return it.

    Details must never contain email bodies or secrets; callers pass identifiers,
    rule ids, reasons and short metadata only.
    """
    event = AuditEvent(
        actor=actor,
        event_type=event_type,
        email_id=email_id,
        proposed_action_id=proposed_action_id,
        details=details or {},
    )
    session.add(event)
    session.flush()
    logger.info(
        "audit %s actor=%s email=%s action=%s", event_type, actor, email_id, proposed_action_id
    )
    return event
