"""Runs approved actions: locking, exactly-once, retries with backoff, undo, audit events."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import ActionStatus, AuditActor, ExecutionOperation, ExecutionStatus
from app.db.models import ActionExecution, Email, ProposedAction
from app.errors import NotFoundError
from app.executors.base import ExecutionContext, ExecutionResult, ExecutorError
from app.executors.registry import ExecutorFactory, get_executor
from app.schemas.actions import validate_payload

logger = logging.getLogger(__name__)

RUNNABLE = frozenset({ActionStatus.AUTO_APPROVED, ActionStatus.APPROVED})


class ActionStateError(Exception):
    """The action is not in a state that allows the requested operation."""


def lock_action(session: Session, action_id: uuid.UUID) -> ProposedAction:
    """Load an action with a row lock so two workers or reviewers cannot both act on it."""
    action = session.scalar(
        select(ProposedAction)
        .where(ProposedAction.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if action is None:
        raise NotFoundError(f"action {action_id} not found")
    return action


def last_success(session: Session, action_id: uuid.UUID) -> ActionExecution | None:
    """The successful forward execution of an action, if any."""
    return session.scalar(
        select(ActionExecution)
        .where(
            ActionExecution.proposed_action_id == action_id,
            ActionExecution.operation == ExecutionOperation.EXECUTE,
            ActionExecution.status == ExecutionStatus.SUCCESS,
        )
        .order_by(ActionExecution.attempt.desc())
        .limit(1)
    )


def execute_action(
    session: Session,
    action_id: uuid.UUID,
    settings: Settings,
    *,
    factory: ExecutorFactory = get_executor,
    sleep: Callable[[float], None] = time.sleep,
) -> ActionStatus:
    """Execute an approved action at most once. Returns the resulting status.

    Safe to call repeatedly: anything not waiting to run is left untouched.
    Commits after claiming the action and after every attempt.
    """
    action = lock_action(session, action_id)
    if action.status not in RUNNABLE:
        session.commit()
        return action.status
    if last_success(session, action.id):
        action.status = ActionStatus.EXECUTED
        session.commit()
        return action.status
    if action.status is ActionStatus.AUTO_APPROVED and not settings.auto_execute_enabled:
        return _hold_for_approval(session, action)

    action.status = ActionStatus.EXECUTING
    _event(session, action, EventType.ACTION_EXECUTING)
    session.commit()

    def run() -> ExecutionResult:
        payload = validate_payload(action.action_type, action.payload)
        return factory(action.action_type, settings).execute(_context(session, action), payload)

    error: ExecutorError | None = None
    for number in range(1, settings.executor_max_attempts + 1):
        row, error = _attempt(session, action, ExecutionOperation.EXECUTE, run)
        if error is None:
            action.status = ActionStatus.EXECUTED
            _event(session, action, EventType.ACTION_EXECUTED, external_ref=row.external_ref)
            session.commit()
            return action.status
        _event(
            session, action, EventType.ACTION_ATTEMPT_FAILED, attempt=row.attempt, error=str(error)
        )
        session.commit()
        if not error.retryable:
            break
        if number < settings.executor_max_attempts:
            sleep(settings.executor_backoff_seconds * 2 ** (number - 1))
    action.status = ActionStatus.FAILED
    _event(session, action, EventType.ACTION_FAILED, error=str(error))
    session.commit()
    return action.status


def undo_deadline(session: Session, action: ProposedAction, settings: Settings) -> datetime | None:
    """When undo stops being available; None if the action is not currently executed."""
    if action.status is not ActionStatus.EXECUTED:
        return None
    done = last_success(session, action.id)
    if done is None or done.finished_at is None:
        return None
    return done.finished_at + timedelta(hours=settings.undo_window_hours)


def undo_action(
    session: Session,
    action_id: uuid.UUID,
    settings: Settings,
    *,
    reviewer: str,
    factory: ExecutorFactory = get_executor,
) -> ActionStatus:
    """Reverse an executed action within the undo window.

    Raises `ActionStateError` when undo is not allowed and `ExecutorError` when the
    external system refuses; in both cases the action stays executed.
    """
    action = lock_action(session, action_id)
    deadline = undo_deadline(session, action, settings)
    done = last_success(session, action.id)
    if deadline is None or done is None:
        raise ActionStateError(f"cannot undo an action that is {action.status.value}")
    if datetime.now(UTC) > deadline:
        raise ActionStateError(f"the {settings.undo_window_hours}h undo window has passed")
    result = ExecutionResult(done.external_ref or "", done.response)

    def run() -> ExecutionResult:
        factory(action.action_type, settings).undo(_context(session, action), result)
        return result

    _, error = _attempt(session, action, ExecutionOperation.UNDO, run)
    details: dict[str, object] = {"reviewer": reviewer, "external_ref": result.external_ref}
    if error:
        _event(
            session,
            action,
            EventType.ACTION_UNDO_FAILED,
            actor=AuditActor.USER,
            error=str(error),
            **details,
        )
        session.commit()
        raise error
    action.status = ActionStatus.UNDONE
    _event(session, action, EventType.ACTION_UNDONE, actor=AuditActor.USER, **details)
    session.commit()
    return action.status


def recover_stuck_actions(session: Session, older_than: timedelta) -> int:
    """Mark actions whose worker died mid-run as failed, so a person can retry them."""
    stuck = session.scalars(
        select(ProposedAction)
        .where(
            ProposedAction.status == ActionStatus.EXECUTING,
            ProposedAction.updated_at < datetime.now(UTC) - older_than,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for action in stuck:
        action.status = ActionStatus.FAILED
        _event(
            session,
            action,
            EventType.ACTION_FAILED,
            actor=AuditActor.SYSTEM,
            error="the worker stopped before finishing",
        )
    session.commit()
    return len(stuck)


def _event(
    session: Session,
    action: ProposedAction,
    event_type: str,
    *,
    actor: AuditActor = AuditActor.EXECUTOR,
    **details: object,
) -> None:
    record_event(
        session,
        actor=actor,
        event_type=event_type,
        email_id=action.email_id,
        proposed_action_id=action.id,
        details={"action_type": action.action_type.value, **details},
    )


def _hold_for_approval(session: Session, action: ProposedAction) -> ActionStatus:
    """The kill switch was flipped after this action was queued."""
    action.status = ActionStatus.PENDING_APPROVAL
    rule_id, reason = "kill_switch.auto_execute_disabled", "automatic execution is switched off"
    action.policy_rule_ids = [*action.policy_rule_ids, rule_id]
    action.policy_reasons = [*action.policy_reasons, reason]
    _event(
        session,
        action,
        EventType.POLICY_DECIDED,
        actor=AuditActor.POLICY,
        rule_ids=[rule_id],
        status=action.status.value,
    )
    session.commit()
    return action.status


def _context(session: Session, action: ProposedAction) -> ExecutionContext:
    email = session.get_one(Email, action.email_id)
    return ExecutionContext(
        session=session,
        email_id=email.id,
        gmail_message_id=email.gmail_message_id,
        rfc_message_id=email.rfc_message_id,
        idempotency_key=action.idempotency_key,
    )


def _attempt(
    session: Session,
    action: ProposedAction,
    operation: ExecutionOperation,
    run: Callable[[], ExecutionResult],
) -> tuple[ActionExecution, ExecutorError | None]:
    """Run one attempt inside a savepoint and record it. Returns the row and any error."""
    previous = session.scalar(
        select(func.max(ActionExecution.attempt)).where(
            ActionExecution.proposed_action_id == action.id,
            ActionExecution.operation == operation,
        )
    )
    row = ActionExecution(
        proposed_action_id=action.id,
        operation=operation,
        attempt=(previous or 0) + 1,
        status=ExecutionStatus.FAILED,
        started_at=datetime.now(UTC),
    )
    error: ExecutorError | None = None
    try:
        with session.begin_nested():
            result = run()
        row.status = ExecutionStatus.SUCCESS
        row.external_ref = result.external_ref
        row.response = result.response
    except ExecutorError as exc:
        error = exc
    except Exception as exc:  # a bug must not leave the action stuck in "executing"
        # The message may quote the payload, so it is only logged at DEBUG.
        logger.error(
            "unexpected %s in executor for action %s",
            type(exc).__name__,
            action.id,
            exc_info=logger.isEnabledFor(logging.DEBUG),
        )
        error = ExecutorError(f"unexpected {type(exc).__name__}", retryable=False)
    row.error = str(error) if error else None
    row.finished_at = datetime.now(UTC)
    session.add(row)
    session.flush()
    return row, error
