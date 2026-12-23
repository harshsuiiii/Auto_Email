"""Process one stored email: run the analysis, then persist it with a full audit trail."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.logger import EventType, record_event
from app.config import Settings
from app.db.enums import ActionStatus, ActionType, AuditActor, EmailStatus, LLMPurpose
from app.db.models import Classification, Email, ProposedAction
from app.errors import NotFoundError
from app.llm.calls import persist_call
from app.llm.provider import LLMError, LLMProvider
from app.pipeline.analyze import Analysis, EmailFacts, Proposal, ReviewerInput, analyze
from app.pipeline.duplicates import find_duplicate_invoice, lock_invoice_number
from app.schemas.actions import InvoiceSheetPayload
from app.schemas.extraction import ClassificationResult

logger = logging.getLogger(__name__)

# Still open for a new decision when an email is processed again. Anything else has
# run, is about to run, or was settled by a person, and is left alone.
_REPLACEABLE = frozenset({ActionStatus.PENDING_APPROVAL, ActionStatus.BLOCKED, ActionStatus.FAILED})
_COMMITTED = frozenset(
    {
        ActionStatus.AUTO_APPROVED,
        ActionStatus.APPROVED,
        ActionStatus.EXECUTING,
        ActionStatus.EXECUTED,
    }
)


def process_email(
    session: Session,
    email_id: uuid.UUID,
    settings: Settings,
    get_provider: Callable[[], LLMProvider],
    reviewer: ReviewerInput | None = None,
) -> list[uuid.UUID]:
    """Process an email with status `new`. Returns the ids of actions ready to execute.

    Calling it again for an email that is not `new` does nothing, so duplicate
    deliveries of the same task are harmless.
    """
    reviewer = reviewer or ReviewerInput()
    email = lock_email(session, email_id)
    if email.status is not EmailStatus.NEW:
        session.commit()
        return []
    email.status = EmailStatus.PROCESSING
    _event(session, email, AuditActor.SYSTEM, EventType.EMAIL_PROCESSING)
    session.commit()
    if email.body_purged_at:
        _fail(session, email, "the email body was already purged")
        return []

    executed = frozenset(a.action_type for a in email_actions(session, email.id, _COMMITTED))

    def find_duplicate(payload: InvoiceSheetPayload) -> str | None:
        lock_invoice_number(session, payload)
        return find_duplicate_invoice(session, email.id, email.from_address, payload)

    try:
        analysis = analyze(
            get_provider(),
            _facts(email),
            settings,
            reviewer=reviewer,
            executed_types=executed,
            find_duplicate=find_duplicate,
        )
    except LLMError as exc:
        _fail(session, email, str(exc))
        return []
    except Exception as exc:  # the text of unknown errors may quote the email, so keep it out
        logger.error(
            "processing email %s failed: %s",
            email.id,
            type(exc).__name__,
            exc_info=logger.isEnabledFor(logging.DEBUG),
        )
        _fail(session, email, f"unexpected {type(exc).__name__}")
        return []
    return _persist(session, email, analysis, reviewer)


def lock_email(session: Session, email_id: uuid.UUID) -> Email:
    """Load an email with a row lock."""
    email = session.scalar(
        select(Email)
        .where(Email.id == email_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if email is None:
        raise NotFoundError(f"email {email_id} not found")
    return email


def email_actions(
    session: Session, email_id: uuid.UUID, statuses: frozenset[ActionStatus]
) -> list[ProposedAction]:
    """Actions of one email in any of `statuses`, locked."""
    query = select(ProposedAction).where(
        ProposedAction.email_id == email_id, ProposedAction.status.in_(statuses)
    )
    return list(session.scalars(query.with_for_update()))


def recover_stuck_emails(session: Session, older_than: timedelta) -> int:
    """Fail emails whose worker died while processing, so a person can reprocess them."""
    query = select(Email).where(
        Email.status == EmailStatus.PROCESSING,
        Email.updated_at < datetime.now(UTC) - older_than,
    )
    stuck = session.scalars(query.with_for_update(skip_locked=True)).all()
    for email in stuck:
        _fail(session, email, "the worker stopped before finishing", commit=False)
    session.commit()
    return len(stuck)


def _facts(email: Email) -> EmailFacts:
    heuristics: dict[str, Any] = email.sanitization.get("heuristics", {})
    return EmailFacts(
        gmail_message_id=email.gmail_message_id,
        thread_id=email.thread_id,
        from_address=email.from_address,
        from_name=email.from_name,
        sender_verified=email.sender_verified,
        subject=email.subject,
        received_at=email.received_at,
        body=email.body_latest or email.body_text or "",
        attachment_text=email.attachment_text or "",
        heuristic_score=heuristics.get("score", 0),
        heuristic_reasons=tuple(heuristics.get("reasons", ())),
    )


def _event(
    session: Session,
    email: Email,
    actor: AuditActor,
    event_type: str,
    action: ProposedAction | None = None,
    **details: object,
) -> None:
    record_event(
        session,
        actor=actor,
        event_type=event_type,
        email_id=email.id,
        proposed_action_id=action.id if action else None,
        details=details,
    )


def _fail(session: Session, email: Email, error: str, *, commit: bool = True) -> None:
    email.status = EmailStatus.FAILED
    email.error = error
    email.needs_review = True
    email.review_reasons = [error]
    # The error itself can quote the email, so the permanent audit log only gets the fact.
    _event(session, email, AuditActor.SYSTEM, EventType.EMAIL_FAILED)
    if commit:
        session.commit()


def _persist(
    session: Session, email: Email, analysis: Analysis, reviewer: ReviewerInput
) -> list[uuid.UUID]:
    outcome = analysis.outcome
    classify_call_id: uuid.UUID | None = None
    for record in analysis.calls:
        row = persist_call(session, record, email.id)
        if record.purpose is LLMPurpose.CLASSIFY and record.success:
            classify_call_id = row.id
    if outcome.result is None:
        _fail(session, email, outcome.error or "classification failed")
        return []

    result = outcome.result
    classification = _classification(email, analysis, reviewer, result, classify_call_id)
    session.add(classification)
    session.flush()
    _event(
        session,
        email,
        AuditActor.LLM,
        EventType.EMAIL_CLASSIFIED,
        classification_id=str(classification.id),
        category=result.category.value,
        effective_category=analysis.category.value if analysis.category else None,
        confidence=result.confidence,
        model=outcome.model,
        prompt_version=outcome.prompt_version,
        truncated=outcome.truncated,
    )
    if outcome.evidence_failures:
        fields = [failure.field for failure in outcome.evidence_failures]
        _event(session, email, AuditActor.SYSTEM, EventType.EVIDENCE_REJECTED, fields=fields)
    if analysis.injection_suspected:
        _event(
            session,
            email,
            AuditActor.POLICY,
            EventType.INJECTION_FLAGGED,
            reasons=analysis.injection_reasons,
            reviewer_cleared=reviewer.clear_injection,
        )

    ready = _persist_proposals(session, email, classification, analysis.proposals)
    email.status = EmailStatus.PROCESSED
    email.error = None
    email.needs_review = bool(analysis.review_reasons)
    email.review_reasons = list(analysis.review_reasons)
    session.commit()
    return ready


def _classification(
    email: Email,
    analysis: Analysis,
    reviewer: ReviewerInput,
    result: ClassificationResult,
    llm_call_id: uuid.UUID | None,
) -> Classification:
    fields: dict[str, dict[str, Any]] = result.fields.model_dump(mode="json")
    return Classification(
        email_id=email.id,
        category=result.category,
        confidence=result.confidence,
        summary=result.summary,
        extracted={name: item["value"] for name, item in fields.items()},
        field_confidences={name: item["confidence"] for name, item in fields.items()},
        evidence={name: item["evidence"] for name, item in fields.items()},
        evidence_failures=[f.as_dict() for f in analysis.outcome.evidence_failures],
        injection_suspected=analysis.injection_suspected,
        injection_reasons=analysis.injection_reasons,
        reviewer_cleared=reviewer.clear_injection,
        model=analysis.outcome.model,
        prompt_version=analysis.outcome.prompt_version,
        llm_call_id=llm_call_id,
    )


def _persist_proposals(
    session: Session, email: Email, classification: Classification, proposals: list[Proposal]
) -> list[uuid.UUID]:
    existing = {
        action.idempotency_key: action
        for action in email_actions(session, email.id, frozenset(ActionStatus))
    }
    new_keys = {proposal.key for proposal in proposals}
    for key, action in existing.items():
        if key not in new_keys and action.status in _REPLACEABLE:
            action.status = ActionStatus.REJECTED
            _event(
                session,
                email,
                AuditActor.SYSTEM,
                EventType.ACTION_REJECTED,
                action,
                reason="replaced when the email was processed again",
            )

    ready: list[uuid.UUID] = []
    for proposal in proposals:
        action_type: ActionType = proposal.candidate.action_type
        decision = proposal.decision
        found = existing.get(proposal.key)
        if found and found.status not in _REPLACEABLE:
            _event(
                session,
                email,
                AuditActor.SYSTEM,
                EventType.ACTION_DUPLICATE,
                found,
                action_type=action_type.value,
                status=found.status.value,
            )
            continue
        action = found or ProposedAction(
            email_id=email.id, action_type=action_type, idempotency_key=proposal.key
        )
        action.classification_id = classification.id
        action.payload = proposal.candidate.payload_json()
        action.risk_tier = decision.tier
        action.policy_rule_ids = decision.rule_ids
        action.policy_reasons = decision.reasons
        action.status = decision.status
        session.add(action)
        session.flush()
        _event(
            session,
            email,
            AuditActor.SYSTEM,
            EventType.ACTION_PROPOSED,
            action,
            action_type=action_type.value,
        )
        _event(
            session,
            email,
            AuditActor.POLICY,
            EventType.POLICY_DECIDED,
            action,
            tier=decision.tier.value,
            status=decision.status.value,
            rule_ids=decision.rule_ids,
            reasons=decision.reasons,
        )
        if decision.status is ActionStatus.AUTO_APPROVED:
            ready.append(action.id)
    return ready
