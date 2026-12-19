"""The audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import DbDep, UserDep
from app.api.routes.actions import Limit
from app.db.enums import AuditActor
from app.db.models import AuditEvent
from app.schemas.api import AuditEventOut, AuditPage

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
def list_events(
    _: UserDep,
    db: DbDep,
    email_id: uuid.UUID | None = None,
    action_id: uuid.UUID | None = None,
    actor: AuditActor | None = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before_id: int | None = None,
    limit: Limit = 100,
) -> AuditPage:
    """Audit events, newest first. `event_type` also matches a prefix such as `action.`."""
    conditions: list[Any] = []
    if email_id:
        conditions.append(AuditEvent.email_id == email_id)
    if action_id:
        conditions.append(AuditEvent.proposed_action_id == action_id)
    if actor:
        conditions.append(AuditEvent.actor == actor)
    if event_type:
        conditions.append(AuditEvent.event_type.startswith(event_type, autoescape=True))
    if since:
        conditions.append(AuditEvent.occurred_at >= since)
    if until:
        conditions.append(AuditEvent.occurred_at < until)
    if before_id is not None:
        conditions.append(AuditEvent.id < before_id)
    # One extra row tells us whether there is another page.
    rows = db.scalars(
        select(AuditEvent).where(*conditions).order_by(AuditEvent.id.desc()).limit(limit + 1)
    ).all()
    page = rows[:limit]
    return AuditPage(
        items=[AuditEventOut.model_validate(row) for row in page],
        next_before_id=page[-1].id if len(rows) > limit else None,
    )
