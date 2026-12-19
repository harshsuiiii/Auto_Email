"""Small builders for database rows used across tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import ActionStatus, ActionType, Category, RiskTier
from app.db.models import AuditEvent, Classification, Email, ProposedAction
from app.proposals.idempotency import idempotency_key

PAYLOADS: dict[ActionType, dict[str, Any]] = {
    ActionType.LABEL_EMAIL: {"label": "MailPilot/Invoice"},
    ActionType.LOG_INVOICE_TO_SHEET: {
        "sheet_id": "sheet-1",
        "sheet_range": "Invoices!A:J",
        "vendor_name": "Acme",
        "amount": "100",
        "currency": "INR",
    },
    ActionType.CREATE_TICKET: {"title": "Export broken", "customer_email": "c@client.example"},
    ActionType.ADD_LEAD_TO_CRM: {
        "crm_backend": "local",
        "name": "Asha Rao",
        "email": "asha@lead.example",
        "need": "CRM setup",
    },
    ActionType.CREATE_CALENDAR_HOLD: {
        "calendar_id": "cal-1",
        "title": "Hold: Sync",
        "start": "2026-01-12T15:00:00+05:30",
        "end": "2026-01-12T15:30:00+05:30",
        "attendees_note": ["Karthik"],
    },
    ActionType.CREATE_REPLY_DRAFT: {
        "to": "sender@client.example",
        "thread_id": "thread-1",
        "subject": "Re: Hello",
        "body": "Thanks for writing.",
    },
    ActionType.NO_ACTION: {},
}


def make_email(db: Session, **overrides: Any) -> Email:
    """Insert an email row."""
    unique = uuid.uuid4().hex
    values: dict[str, Any] = {
        "gmail_message_id": f"msg-{unique}",
        "thread_id": "thread-1",
        "rfc_message_id": f"<{unique}@client.example>",
        "from_address": "sender@client.example",
        "subject": "Hello",
        "body_text": "Hello there",
        "received_at": datetime.now(UTC),
    }
    email = Email(**{**values, **overrides})
    db.add(email)
    db.flush()
    return email


def make_classification(db: Session, email: Email, **overrides: Any) -> Classification:
    """Insert a classification row."""
    values: dict[str, Any] = {
        "category": Category.OTHER,
        "confidence": 0.9,
        "model": "mock",
        "prompt_version": "v1",
    }
    classification = Classification(email_id=email.id, **{**values, **overrides})
    db.add(classification)
    db.flush()
    return classification


def make_action(
    db: Session,
    action_type: ActionType = ActionType.LABEL_EMAIL,
    status: ActionStatus = ActionStatus.AUTO_APPROVED,
    email: Email | None = None,
    payload: dict[str, Any] | None = None,
) -> ProposedAction:
    """Insert a proposed action with a valid payload."""
    email = email or make_email(db)
    body = PAYLOADS[action_type] if payload is None else payload
    action = ProposedAction(
        email_id=email.id,
        classification_id=make_classification(db, email).id,
        action_type=action_type,
        payload=body,
        risk_tier=RiskTier.LOW,
        policy_rule_ids=[],
        policy_reasons=[],
        status=status,
        idempotency_key=idempotency_key(email.gmail_message_id, action_type, body),
    )
    db.add(action)
    db.flush()
    return action


def event_types(db: Session, action: ProposedAction) -> list[str]:
    """Audit event names for an action, oldest first."""
    return list(
        db.scalars(
            select(AuditEvent.event_type)
            .where(AuditEvent.proposed_action_id == action.id)
            .order_by(AuditEvent.id)
        )
    )
