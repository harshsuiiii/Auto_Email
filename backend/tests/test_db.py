"""Data-layer tests: constraints, append-only audit trigger, audit logger."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.db.enums import (
    ActionStatus,
    ActionType,
    AuditActor,
    Category,
    RiskTier,
)
from app.db.models import AuditEvent, Classification, Email, ProposedAction


def make_email(db: Session, gmail_id: str | None = None) -> Email:
    email = Email(
        gmail_message_id=gmail_id or f"msg-{uuid.uuid4()}",
        from_address="sender@example.com",
        subject="Hello",
        received_at=datetime.now(UTC),
        body_text="Body",
        body_latest="Body",
    )
    db.add(email)
    db.flush()
    return email


def test_gmail_message_id_is_unique(db: Session) -> None:
    make_email(db, "dup-1")
    with pytest.raises(IntegrityError), db.begin_nested():
        make_email(db, "dup-1")


def test_idempotency_key_is_unique(db: Session) -> None:
    email = make_email(db)
    classification = Classification(
        email_id=email.id, category=Category.OTHER, confidence=0.9, model="m", prompt_version="v1"
    )
    db.add(classification)
    db.flush()

    def action() -> ProposedAction:
        return ProposedAction(
            email_id=email.id,
            classification_id=classification.id,
            action_type=ActionType.LABEL_EMAIL,
            payload={"label": "MailPilot/Other"},
            risk_tier=RiskTier.LOW,
            status=ActionStatus.AUTO_APPROVED,
            idempotency_key="k" * 64,
        )

    db.add(action())
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add_all([action()])


def test_record_event_appends(db: Session) -> None:
    email = make_email(db)
    event = record_event(
        db,
        actor=AuditActor.SYSTEM,
        event_type=EventType.EMAIL_INGESTED,
        email_id=email.id,
        details={"source": "test"},
    )
    assert event.id is not None
    stored = db.scalars(select(AuditEvent).where(AuditEvent.email_id == email.id)).one()
    assert stored.details == {"source": "test"}
    assert stored.actor is AuditActor.SYSTEM


def test_audit_events_reject_update(db: Session) -> None:
    event = record_event(db, actor=AuditActor.SYSTEM, event_type="test.event")
    with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
        db.execute(
            update(AuditEvent).where(AuditEvent.id == event.id).values(event_type="tampered")
        )


def test_audit_events_reject_delete(db: Session) -> None:
    event = record_event(db, actor=AuditActor.SYSTEM, event_type="test.event")
    with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
        db.execute(delete(AuditEvent).where(AuditEvent.id == event.id))


def test_audit_events_reject_truncate(db: Session) -> None:
    with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
        db.execute(text("TRUNCATE audit_events CASCADE"))
