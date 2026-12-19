"""Database queries that build API responses."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Classification, Email, ProposedAction
from app.executors.service import undo_deadline
from app.schemas.actions import DESTINATION_FIELDS
from app.schemas.api import ActionOut, ActionWithEmail, EmailSummary


def latest_classifications(
    session: Session, email_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Classification]:
    """The newest classification of each email."""
    rows = session.scalars(
        select(Classification)
        .ext(distinct_on(Classification.email_id))
        .where(Classification.email_id.in_(list(email_ids)))
        .order_by(Classification.email_id, Classification.created_at.desc())
    )
    return {row.email_id: row for row in rows}


def email_summary(email: Email, classification: Classification | None) -> EmailSummary:
    """Summarize an email for a list."""
    summary = EmailSummary.model_validate(email)
    if classification:
        summary.category = classification.category
        summary.confidence = classification.confidence
    return summary


def action_out(session: Session, action: ProposedAction, settings: Settings) -> ActionOut:
    """An action with its locked fields and undo deadline."""
    out = ActionOut.model_validate(action)
    out.locked_fields = sorted(DESTINATION_FIELDS[action.action_type])
    out.undo_until = undo_deadline(session, action, settings)
    return out


def actions_with_emails(
    session: Session, actions: list[ProposedAction], settings: Settings
) -> list[ActionWithEmail]:
    """Join actions to their emails without one query per row."""
    ids = {action.email_id for action in actions}
    emails = {e.id: e for e in session.scalars(select(Email).where(Email.id.in_(ids)))}
    classifications = latest_classifications(session, ids)
    return [
        ActionWithEmail(
            action=action_out(session, action, settings),
            email=email_summary(emails[action.email_id], classifications.get(action.email_id)),
        )
        for action in actions
    ]


def like_pattern(text: str) -> str:
    """Escape LIKE wildcards in a user's search text."""
    escaped: Any = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
