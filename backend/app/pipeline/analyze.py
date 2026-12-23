"""The decision core: classify, propose, apply policy. No database and no side effects.

The worker and the evaluation runner both call `analyze`, so the eval measures the
same code that runs in production.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from app.config import Settings
from app.db.enums import ActionType, Category
from app.llm.calls import LLMCallRecord
from app.llm.classify import ClassifierInput, ClassifyOutcome, classify_email
from app.llm.draft import generate_draft
from app.llm.provider import LLMProvider
from app.policy.engine import evaluate
from app.policy.models import PolicyDecision, PolicyInput, known_senders_for, rules_for
from app.proposals.idempotency import idempotency_key
from app.proposals.mapping import CANDIDATE_ACTIONS, effective_category
from app.proposals.payloads import Candidate, EmailContext, build_candidates
from app.schemas.actions import ActionPayload, InvoiceSheetPayload

MAX_REASON_CHARS = 200


@dataclass(frozen=True)
class EmailFacts:
    """Stored, sanitized facts about one email."""

    gmail_message_id: str
    thread_id: str | None
    from_address: str
    from_name: str | None
    sender_verified: bool
    subject: str
    received_at: datetime
    body: str
    attachment_text: str = ""
    heuristic_score: int = 0
    heuristic_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewerInput:
    """What a person decided when asking for an email to be processed again."""

    category: Category | None = None
    clear_injection: bool = False


@dataclass(frozen=True)
class Proposal:
    """A candidate action with its policy decision."""

    candidate: Candidate
    decision: PolicyDecision
    key: str


@dataclass
class Analysis:
    """Everything decided about one email."""

    outcome: ClassifyOutcome
    category: Category | None = None
    injection_suspected: bool = False
    injection_reasons: list[str] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    calls: list[LLMCallRecord] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)


def policy_input(
    action_type: ActionType,
    payload: ActionPayload,
    *,
    field_confidences: dict[str, float],
    sender_known: bool,
    injection_suspected: bool,
    injection_reasons: list[str],
    reviewer_cleared: bool,
    already_executed: bool = False,
    duplicate_invoice: str | None = None,
) -> PolicyInput:
    """Collect what the policy engine needs to know about one action."""
    invoice = payload if isinstance(payload, InvoiceSheetPayload) else None
    return PolicyInput(
        action_type=action_type,
        field_confidences=field_confidences,
        amount=invoice.amount if invoice else None,
        currency=invoice.currency if invoice else None,
        sender_known=sender_known,
        injection_suspected=injection_suspected,
        injection_reasons=tuple(injection_reasons),
        reviewer_cleared=reviewer_cleared,
        already_executed=already_executed,
        duplicate_invoice=duplicate_invoice,
    )


def is_known_sender(address: str, verified: bool, settings: Settings) -> bool:
    """A listed address only counts when Gmail authenticated the message."""
    return verified and known_senders_for(settings).contains(address)


def analyze(
    provider: LLMProvider,
    facts: EmailFacts,
    settings: Settings,
    *,
    reviewer: ReviewerInput | None = None,
    executed_types: frozenset[ActionType] = frozenset(),
    find_duplicate: Callable[[InvoiceSheetPayload], str | None] | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> Analysis:
    """Classify an email and decide what should happen with it.

    `find_duplicate` looks for the same invoice in other emails. It is passed in because
    this module does not touch the database.
    """
    reviewer = reviewer or ReviewerInput()
    rules = rules_for(settings)
    model_input = ClassifierInput(
        from_address=facts.from_address,
        from_name=facts.from_name,
        subject=facts.subject,
        received_at=facts.received_at,
        body=facts.body,
        attachment_text=facts.attachment_text,
    )
    outcome = classify_email(
        provider,
        model_input,
        settings,
        model=model,
        prompt_version=prompt_version,
        reviewer_category=reviewer.category,
    )
    analysis = Analysis(outcome=outcome, calls=list(outcome.calls))
    result = outcome.result
    if result is None:
        analysis.review_reasons.append(outcome.error or "classification failed")
        return analysis

    reasons = [f"model: {reason[:MAX_REASON_CHARS]}" for reason in result.injection_reasons]
    if facts.heuristic_score >= rules.thresholds.injection_score:
        analysis.injection_suspected = True
        reasons += [f"pattern: {reason}" for reason in facts.heuristic_reasons]
    if result.injection_suspected:
        analysis.injection_suspected = True
        reasons = reasons or ["model: flagged without a reason"]
    analysis.injection_reasons = reasons if analysis.injection_suspected else []
    if analysis.injection_suspected and not reviewer.clear_injection:
        analysis.review_reasons.append("possible prompt injection")

    minimum = rules.thresholds.min_classification_confidence
    if reviewer.category:
        analysis.category = reviewer.category
    else:
        analysis.category = effective_category(result.category, result.confidence, minimum)
        if result.confidence < minimum:
            analysis.review_reasons.append(
                f"classification confidence {result.confidence:.2f} is below {minimum:.2f}"
            )

    draft_body = ""
    blocked = analysis.injection_suspected and not reviewer.clear_injection
    if ActionType.CREATE_REPLY_DRAFT in CANDIDATE_ACTIONS[analysis.category] and not blocked:
        draft = generate_draft(provider, model_input, analysis.category, settings)
        analysis.calls.append(draft.call)
        draft_body = draft.body or ""

    context = EmailContext(facts.from_address, facts.subject, facts.thread_id)
    sender_known = is_known_sender(facts.from_address, facts.sender_verified, settings)
    for candidate in build_candidates(result, analysis.category, context, settings, draft_body):
        payload = candidate.payload
        duplicate = (
            find_duplicate(payload)
            if find_duplicate and isinstance(payload, InvoiceSheetPayload)
            else None
        )
        decision = evaluate(
            policy_input(
                candidate.action_type,
                candidate.payload,
                field_confidences=candidate.field_confidences,
                sender_known=sender_known,
                injection_suspected=analysis.injection_suspected,
                injection_reasons=analysis.injection_reasons,
                reviewer_cleared=reviewer.clear_injection,
                already_executed=candidate.action_type in executed_types,
                duplicate_invoice=duplicate,
            ),
            rules,
            settings,
        )
        key = idempotency_key(
            facts.gmail_message_id, candidate.action_type, candidate.payload_json()
        )
        analysis.proposals.append(Proposal(candidate, decision, key))
    return analysis
