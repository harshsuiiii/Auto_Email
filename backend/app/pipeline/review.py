"""Reviewer decisions: approve, edit and approve, reject, retry, reprocess."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import (
    ActionStatus,
    ActionType,
    ApprovalDecision,
    AuditActor,
    EmailStatus,
)
from app.db.models import Approval, Classification, Email, ProposedAction
from app.executors.service import ActionStateError, lock_action
from app.pipeline.analyze import ReviewerInput, is_known_sender, policy_input
from app.pipeline.duplicates import find_duplicate_invoice
from app.pipeline.process import lock_email
from app.policy.engine import evaluate
from app.policy.models import rules_for
from app.schemas.actions import InvoiceSheetPayload, apply_edits, validate_payload

_REJECTABLE = frozenset({ActionStatus.PENDING_APPROVAL, ActionStatus.BLOCKED, ActionStatus.FAILED})


class InvalidEditError(ValueError):
    """An edited payload does not fit the action's schema."""

    def __init__(self, problems: list[dict[str, str]]) -> None:
        super().__init__("invalid edit")
        self.problems = problems


def approve(session: Session, action_id: uuid.UUID, reviewer: str) -> ProposedAction:
    """Approve a pending action unchanged."""
    action = _pending(session, action_id)
    try:
        validate_payload(action.action_type, action.payload)
    except ValidationError as exc:
        raise ActionStateError("the stored payload is invalid; edit it before approving") from exc
    _require_draft_text(action.action_type, action.payload)
    return _approve(session, action, reviewer, ApprovalDecision.APPROVE, None)


def edit_and_approve(
    session: Session,
    action_id: uuid.UUID,
    edits: dict[str, Any],
    reviewer: str,
    settings: Settings,
) -> ProposedAction:
    """Approve a pending action with changes.

    The result is validated again and goes through the policy engine again. The
    action type and every destination field stay as they were.
    """
    action = _pending(session, action_id)
    try:
        edited = apply_edits(action.action_type, action.payload, edits)
    except ValidationError as exc:
        raise InvalidEditError(
            [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()]
        ) from exc
    _require_draft_text(action.action_type, edited)
    email = session.get_one(Email, action.email_id)
    classification = session.get_one(Classification, action.classification_id)
    payload = validate_payload(action.action_type, edited)
    duplicate = (
        find_duplicate_invoice(session, email.id, email.from_address, payload)
        if isinstance(payload, InvoiceSheetPayload)
        else None
    )
    decision = evaluate(
        policy_input(
            action.action_type,
            payload,
            field_confidences={},  # a person has just checked the values
            sender_known=is_known_sender(email.from_address, email.sender_verified, settings),
            injection_suspected=classification.injection_suspected,
            injection_reasons=classification.injection_reasons,
            reviewer_cleared=classification.reviewer_cleared,
            duplicate_invoice=duplicate,
        ),
        rules_for(settings),
        settings,
    )
    if decision.status is ActionStatus.BLOCKED:
        raise ActionStateError("policy blocks this action")
    action.risk_tier = decision.tier
    action.policy_rule_ids = decision.rule_ids
    action.policy_reasons = decision.reasons
    record_event(
        session,
        actor=AuditActor.POLICY,
        event_type=EventType.POLICY_DECIDED,
        email_id=action.email_id,
        proposed_action_id=action.id,
        details={
            "tier": decision.tier.value,
            "rule_ids": decision.rule_ids,
            "after_edit": True,
        },
    )
    return _approve(session, action, reviewer, ApprovalDecision.EDIT_AND_APPROVE, edited)


def reject(
    session: Session, action_id: uuid.UUID, reviewer: str, comment: str | None
) -> ProposedAction:
    """Reject a pending, blocked or failed action."""
    action = lock_action(session, action_id)
    if action.status not in _REJECTABLE:
        raise ActionStateError(f"cannot reject an action that is {action.status.value}")
    action.status = ActionStatus.REJECTED
    _record(session, action, reviewer, ApprovalDecision.REJECT, None, comment)
    _event(session, action, EventType.ACTION_REJECTED, reviewer, has_comment=bool(comment))
    session.commit()
    return action


def retry(session: Session, action_id: uuid.UUID, reviewer: str) -> ProposedAction:
    """Put a failed action back in line. It was approved before, and a person asked again."""
    action = lock_action(session, action_id)
    if action.status is not ActionStatus.FAILED:
        raise ActionStateError(f"cannot retry an action that is {action.status.value}")
    action.status = ActionStatus.APPROVED
    _event(session, action, EventType.ACTION_RETRY, reviewer)
    session.commit()
    return action


def request_reprocess(
    session: Session, email_id: uuid.UUID, choice: ReviewerInput, reviewer: str
) -> Email:
    """Mark an email to be processed again, optionally with the reviewer's own category."""
    email = lock_email(session, email_id)
    if email.status not in (EmailStatus.PROCESSED, EmailStatus.FAILED):
        raise ActionStateError(f"cannot reprocess an email that is {email.status.value}")
    if email.body_purged_at:
        raise ActionStateError("the email content was deleted after the retention period")
    email.status = EmailStatus.NEW
    record_event(
        session,
        actor=AuditActor.USER,
        event_type=EventType.EMAIL_REPROCESS,
        email_id=email.id,
        details={
            "reviewer": reviewer,
            "category": choice.category.value if choice.category else None,
            "clear_injection": choice.clear_injection,
        },
    )
    session.commit()
    return email


def mark_reviewed(session: Session, email_id: uuid.UUID, reviewer: str) -> Email:
    """Take an email off the review list."""
    email = lock_email(session, email_id)
    email.needs_review = False
    record_event(
        session,
        actor=AuditActor.USER,
        event_type=EventType.EMAIL_REVIEWED,
        email_id=email.id,
        details={"reviewer": reviewer},
    )
    session.commit()
    return email


def _pending(session: Session, action_id: uuid.UUID) -> ProposedAction:
    action = lock_action(session, action_id)
    if action.status is not ActionStatus.PENDING_APPROVAL:
        raise ActionStateError(f"cannot approve an action that is {action.status.value}")
    return action


def _require_draft_text(action_type: ActionType, payload: dict[str, Any]) -> None:
    if action_type is ActionType.CREATE_REPLY_DRAFT and not payload["body"].strip():
        raise ActionStateError("the reply is empty; write it before approving")


def _approve(
    session: Session,
    action: ProposedAction,
    reviewer: str,
    decision: ApprovalDecision,
    edited: dict[str, Any] | None,
) -> ProposedAction:
    _record(session, action, reviewer, decision, edited, None)
    if edited is not None:
        changed = sorted(k for k, v in edited.items() if v != action.payload.get(k))
        _event(session, action, EventType.ACTION_EDITED, reviewer, fields=changed)
        action.payload = edited
    action.status = ActionStatus.APPROVED
    _event(session, action, EventType.ACTION_APPROVED, reviewer)
    session.commit()
    return action


def _record(
    session: Session,
    action: ProposedAction,
    reviewer: str,
    decision: ApprovalDecision,
    edited: dict[str, Any] | None,
    comment: str | None,
) -> None:
    session.add(
        Approval(
            proposed_action_id=action.id,
            decision=decision,
            original_payload=action.payload,
            edited_payload=edited,
            reviewer=reviewer,
            comment=comment,
        )
    )


def _event(
    session: Session, action: ProposedAction, event_type: str, reviewer: str, **details: object
) -> None:
    record_event(
        session,
        actor=AuditActor.USER,
        event_type=event_type,
        email_id=action.email_id,
        proposed_action_id=action.id,
        details={"reviewer": reviewer, "action_type": action.action_type.value, **details},
    )
