"""The approval queue, activity list and reviewer decisions."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import DbDep, DispatcherDep, SettingsDep, UserDep
from app.api.views import action_out, actions_with_emails
from app.db.enums import ActionStatus, ActionType
from app.db.models import Approval, ProposedAction
from app.executors.service import lock_action, undo_action
from app.pipeline import review
from app.schemas.api import ActionOut, ActionWithEmail, EditRequest, Page, RejectRequest

router = APIRouter(tags=["actions"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/queue")
def queue(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    status: Literal["pending_approval", "blocked", "failed"] = "pending_approval",
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[ActionWithEmail]:
    """Actions waiting for a person, oldest first."""
    wanted = ProposedAction.status == ActionStatus(status)
    rows = db.scalars(
        select(ProposedAction)
        .where(wanted)
        .order_by(ProposedAction.created_at, ProposedAction.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count(ProposedAction.id)).where(wanted)) or 0
    return Page(items=actions_with_emails(db, list(rows), settings), total=total)


@router.get("/actions")
def activity(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    status: ActionStatus | None = None,
    action_type: ActionType | None = None,
    automatic: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[ActionWithEmail]:
    """Actions, most recently changed first. `automatic` selects those nobody approved."""
    conditions = []
    if status:
        conditions.append(ProposedAction.status == status)
    if action_type:
        conditions.append(ProposedAction.action_type == action_type)
    if automatic is not None:
        reviewed = select(Approval.id).where(Approval.proposed_action_id == ProposedAction.id)
        conditions.append(~reviewed.exists() if automatic else reviewed.exists())
    rows = db.scalars(
        select(ProposedAction)
        .where(*conditions)
        .order_by(ProposedAction.updated_at.desc(), ProposedAction.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count(ProposedAction.id)).where(*conditions)) or 0
    return Page(items=actions_with_emails(db, list(rows), settings), total=total)


@router.post("/actions/{action_id}/approve")
def approve(
    action_id: uuid.UUID, user: UserDep, db: DbDep, settings: SettingsDep, queue: DispatcherDep
) -> ActionOut:
    """Approve an action as proposed."""
    action = review.approve(db, action_id, user.username)
    queue.execute_action(action.id)
    return action_out(db, action, settings)


@router.post("/actions/{action_id}/edit-approve")
def edit_approve(
    action_id: uuid.UUID,
    body: EditRequest,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    queue: DispatcherDep,
) -> ActionOut:
    """Approve an action with changed fields."""
    action = review.edit_and_approve(db, action_id, body.payload, user.username, settings)
    queue.execute_action(action.id)
    return action_out(db, action, settings)


@router.post("/actions/{action_id}/reject")
def reject(
    action_id: uuid.UUID, body: RejectRequest, user: UserDep, db: DbDep, settings: SettingsDep
) -> ActionOut:
    """Reject an action; nothing will be executed."""
    return action_out(db, review.reject(db, action_id, user.username, body.comment), settings)


@router.post("/actions/{action_id}/undo")
def undo(action_id: uuid.UUID, user: UserDep, db: DbDep, settings: SettingsDep) -> ActionOut:
    """Reverse an executed action within the undo window."""
    undo_action(db, action_id, settings, reviewer=user.username)
    return action_out(db, lock_action(db, action_id), settings)


@router.post("/actions/{action_id}/retry")
def retry(
    action_id: uuid.UUID, user: UserDep, db: DbDep, settings: SettingsDep, queue: DispatcherDep
) -> ActionOut:
    """Run a failed action again."""
    action = review.retry(db, action_id, user.username)
    queue.execute_action(action.id)
    return action_out(db, action, settings)
