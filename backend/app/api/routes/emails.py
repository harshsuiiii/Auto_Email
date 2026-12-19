"""Emails: list, detail, reprocess, and clearing the review flag."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, or_, select

from app.api.deps import DbDep, DispatcherDep, SettingsDep, UserDep
from app.api.routes.actions import Limit, Offset
from app.api.views import action_out, email_summary, latest_classifications, like_pattern
from app.db.enums import Category, EmailStatus
from app.db.models import (
    ActionExecution,
    Approval,
    AuditEvent,
    Classification,
    Email,
    ProposedAction,
)
from app.pipeline.analyze import ReviewerInput
from app.pipeline.review import mark_reviewed, request_reprocess
from app.schemas.api import (
    ApprovalOut,
    AuditEventOut,
    ClassificationOut,
    EmailDetail,
    EmailSummary,
    ExecutionOut,
    Page,
    ReprocessRequest,
)

router = APIRouter(prefix="/emails", tags=["emails"])


@router.get("")
def list_emails(
    _: UserDep,
    db: DbDep,
    status: EmailStatus | None = None,
    category: Category | None = None,
    needs_review: bool | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[EmailSummary]:
    """Emails, newest first. `q` searches the subject and sender."""
    conditions: list[Any] = []
    if status:
        conditions.append(Email.status == status)
    if needs_review is not None:
        conditions.append(Email.needs_review.is_(needs_review))
    if category:
        latest = (
            select(Classification.category)
            .where(Classification.email_id == Email.id)
            .order_by(Classification.created_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        conditions.append(latest == category)
    if q:
        pattern = like_pattern(q)
        columns = (Email.subject, Email.from_address, Email.from_name)
        conditions.append(or_(*(column.ilike(pattern, escape="\\") for column in columns)))
    rows = db.scalars(
        select(Email)
        .where(*conditions)
        .order_by(Email.received_at.desc(), Email.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count(Email.id)).where(*conditions)) or 0
    classifications = latest_classifications(db, [row.id for row in rows])
    return Page(
        items=[email_summary(row, classifications.get(row.id)) for row in rows], total=total
    )


@router.get("/{email_id}")
def get_email(email_id: uuid.UUID, _: UserDep, db: DbDep, settings: SettingsDep) -> EmailDetail:
    """One email with its classification, actions, executions, approvals and audit trail."""
    email = db.get(Email, email_id)
    if email is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "email not found")
    classification = latest_classifications(db, [email.id]).get(email.id)
    actions = db.scalars(
        select(ProposedAction)
        .where(ProposedAction.email_id == email.id)
        .order_by(ProposedAction.created_at, ProposedAction.action_type)
    ).all()
    action_ids = [action.id for action in actions]
    executions = db.scalars(
        select(ActionExecution)
        .where(ActionExecution.proposed_action_id.in_(action_ids))
        .order_by(ActionExecution.started_at)
    )
    approvals = db.scalars(
        select(Approval)
        .where(Approval.proposed_action_id.in_(action_ids))
        .order_by(Approval.decided_at)
    )
    audit = db.scalars(
        select(AuditEvent).where(AuditEvent.email_id == email.id).order_by(AuditEvent.id)
    )
    return EmailDetail(
        email=email_summary(email, classification),
        to_addresses=email.to_addresses,
        body_text=email.body_text,
        attachment_text=email.attachment_text,
        attachments=email.attachments_meta,
        body_purged_at=email.body_purged_at,
        error=email.error,
        classification=(
            ClassificationOut.model_validate(classification) if classification else None
        ),
        actions=[action_out(db, action, settings) for action in actions],
        executions=[ExecutionOut.model_validate(row) for row in executions],
        approvals=[ApprovalOut.model_validate(row) for row in approvals],
        audit=[AuditEventOut.model_validate(row) for row in audit],
    )


@router.post("/{email_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
def reprocess(
    email_id: uuid.UUID, body: ReprocessRequest, user: UserDep, db: DbDep, queue: DispatcherDep
) -> EmailSummary:
    """Process an email again, optionally with the reviewer's category."""
    choice = ReviewerInput(body.category, body.clear_injection)
    email = request_reprocess(db, email_id, choice, user.username)
    queue.process_email(email.id, choice)
    return email_summary(email, latest_classifications(db, [email.id]).get(email.id))


@router.post("/{email_id}/reviewed")
def reviewed(email_id: uuid.UUID, user: UserDep, db: DbDep) -> EmailSummary:
    """Take an email off the review list."""
    email = mark_reviewed(db, email_id, user.username)
    return email_summary(email, latest_classifications(db, [email.id]).get(email.id))
