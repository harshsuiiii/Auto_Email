"""Store an email exactly once, keyed by its Gmail message id."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import AuditActor
from app.db.models import Email
from app.parsing.prepare import RawEmail, prepare_email


def is_known(session: Session, gmail_message_id: str) -> bool:
    """True when the message has already been stored."""
    query = select(Email.id).where(Email.gmail_message_id == gmail_message_id)
    return session.scalar(query) is not None


def store_email(session: Session, raw: RawEmail, settings: Settings) -> Email | None:
    """Sanitize and insert an email with status `new`. Returns None for a duplicate.

    The unique constraint is the real guard; the lookup only avoids needless parsing.
    """
    if is_known(session, raw.gmail_message_id):
        return None
    prepared = prepare_email(raw, settings)
    email = Email(
        gmail_message_id=raw.gmail_message_id,
        thread_id=raw.thread_id,
        rfc_message_id=raw.rfc_message_id,
        from_address=raw.from_address,
        from_name=prepared.from_name,
        sender_verified=raw.sender_verified,
        to_addresses=list(raw.to_addresses),
        subject=prepared.subject,
        received_at=raw.received_at,
        body_text=prepared.body_text,
        body_latest=prepared.body_latest,
        attachment_text=prepared.attachment_text or None,
        attachments_meta=prepared.attachments_meta,
        sanitization=prepared.sanitization,
    )
    try:
        with session.begin_nested():
            session.add(email)
    except IntegrityError:
        return None  # another worker stored it first
    record_event(
        session,
        actor=AuditActor.SYSTEM,
        event_type=EventType.EMAIL_INGESTED,
        email_id=email.id,
        details={
            "gmail_message_id": raw.gmail_message_id,
            "sender_verified": raw.sender_verified,
            "attachments": len(raw.attachments),
        },
    )
    return email
