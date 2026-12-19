"""Delete email content after the retention period while keeping the audit metadata."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import AuditActor, EmailStatus
from app.db.models import Classification, Email, LLMCall


def purge_old_bodies(session: Session, settings: Settings) -> int:
    """Blank bodies, attachment text and every stored quote from old emails.

    Age counts from ingestion, since that is how long MailPilot has held the content.
    Emails still being processed are left for the next run.
    """
    cutoff = datetime.now(UTC) - timedelta(days=settings.email_body_retention_days)
    emails = session.scalars(
        select(Email)
        .where(
            Email.created_at < cutoff,
            Email.body_purged_at.is_(None),
            Email.status.not_in([EmailStatus.NEW, EmailStatus.PROCESSING]),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for email in emails:
        email.body_text = email.body_latest = email.attachment_text = email.error = None
        email.body_purged_at = datetime.now(UTC)
        session.execute(
            update(Classification)
            .where(Classification.email_id == email.id)
            .values(evidence={}, evidence_failures=[])
        )
        session.execute(update(LLMCall).where(LLMCall.email_id == email.id).values(error=None))
        record_event(
            session,
            actor=AuditActor.SYSTEM,
            event_type=EventType.EMAIL_BODY_PURGED,
            email_id=email.id,
            details={"retention_days": settings.email_body_retention_days},
        )
    session.commit()
    return len(emails)
