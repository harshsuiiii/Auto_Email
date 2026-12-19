"""Build action payloads from validated fields plus configuration.

Nothing here reads raw email text. Destinations come from settings; the reply
address is the `From` header recorded at ingestion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from app.config import Settings
from app.db.enums import ActionType, Category, Urgency
from app.proposals.mapping import CANDIDATE_ACTIONS, LABEL_NAMES
from app.schemas.actions import (
    ActionPayload,
    CalendarHoldPayload,
    InvoiceSheetPayload,
    LabelPayload,
    LeadPayload,
    ReplyDraftPayload,
    TicketPayload,
)
from app.schemas.extraction import (
    ClassificationResult,
    ExtractedField,
    InvoiceClassification,
    MeetingClassification,
    SalesLeadClassification,
    SupportClassification,
)

_SUBJECT_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?)\s*:\s*)+", re.IGNORECASE)


@dataclass(frozen=True)
class EmailContext:
    """Header facts about the email that payload builders may use."""

    from_address: str
    subject: str
    thread_id: str | None


@dataclass(frozen=True)
class Candidate:
    """A proposed action before the policy decision."""

    action_type: ActionType
    payload: ActionPayload
    # Confidence of every field the payload uses; required but missing fields count as 0.
    field_confidences: dict[str, float] = field(default_factory=dict)

    def payload_json(self) -> dict[str, Any]:
        """JSON-safe payload for storage."""
        return self.payload.model_dump(mode="json")


def _confidences(fields: Any, required: tuple[str, ...]) -> dict[str, float]:
    used: dict[str, float] = {}
    for name in type(fields).model_fields:
        item: ExtractedField[Any] = getattr(fields, name)
        if item.present:
            used[name] = item.confidence
        elif name in required:
            used[name] = 0.0
    return used


def _clean_subject(subject: str) -> str:
    return _SUBJECT_PREFIX.sub("", " ".join(subject.split())).strip() or "(no subject)"


def _clip(value: str | None, limit: int) -> str | None:
    return value[:limit] if value else value


def _invoice(result: InvoiceClassification, settings: Settings) -> Candidate:
    f = result.fields
    payload = InvoiceSheetPayload(
        sheet_id=settings.invoice_sheet_id,
        sheet_range=settings.invoice_sheet_range,
        vendor_name=_clip(f.vendor_name.value, 255),
        invoice_number=_clip(f.invoice_number.value, 100),
        amount=f.amount.value,
        currency=f.currency.value.value if f.currency.value else None,
        invoice_date=f.invoice_date.value,
        due_date=f.due_date.value,
        gst_number=_clip(f.gst_number.value, 20),
        line_items=(f.line_items.value or [])[:100],
    )
    required = ("vendor_name", "invoice_number", "amount", "currency")
    return Candidate(ActionType.LOG_INVOICE_TO_SHEET, payload, _confidences(f, required))


def _ticket(result: SupportClassification, ctx: EmailContext) -> Candidate:
    f = result.fields
    payload = TicketPayload(
        title=_clean_subject(ctx.subject)[:255],
        customer_name=_clip(f.customer_name.value, 255),
        customer_email=_clip(f.customer_email.value, 320),
        product=_clip(f.product.value, 255),
        summary=(f.issue_summary.value or result.summary)[:2000],
        urgency=f.urgency.value or Urgency.MEDIUM,
    )
    return Candidate(ActionType.CREATE_TICKET, payload, _confidences(f, ("issue_summary",)))


def _lead(result: SalesLeadClassification, settings: Settings) -> Candidate:
    f = result.fields
    payload = LeadPayload(
        crm_backend=settings.crm_backend,
        name=_clip(f.contact_name.value, 255),
        email=_clip(f.contact_email.value, 320),
        company=_clip(f.company.value, 255),
        need=_clip(f.need.value, 2000),
        budget=_clip(f.budget.value, 255),
        timeline=_clip(f.timeline.value, 255),
    )
    return Candidate(ActionType.ADD_LEAD_TO_CRM, payload, _confidences(f, ("contact_email",)))


def _hold(result: MeetingClassification, ctx: EmailContext, settings: Settings) -> Candidate | None:
    f = result.fields
    if not f.proposed_times.value:
        return None  # nothing to hold; the reply draft still goes out for approval
    start = f.proposed_times.value[0]
    minutes = f.duration_minutes.value or settings.default_meeting_minutes
    payload = CalendarHoldPayload(
        calendar_id=settings.calendar_id,
        title=f"Hold: {f.topic.value or _clean_subject(ctx.subject)}"[:255],
        start=start,
        end=start + timedelta(minutes=minutes),
        attendees_note=(f.attendees.value or [])[:50],
    )
    return Candidate(ActionType.CREATE_CALENDAR_HOLD, payload, _confidences(f, ("proposed_times",)))


def _draft(ctx: EmailContext, body: str) -> Candidate | None:
    if not ctx.from_address:
        return None  # no usable From header, so nobody to address the draft to
    payload = ReplyDraftPayload(
        to=ctx.from_address,
        thread_id=ctx.thread_id,
        subject=f"Re: {_clean_subject(ctx.subject)}"[:500],
        body=body,
    )
    return Candidate(ActionType.CREATE_REPLY_DRAFT, payload)


def build_candidates(
    result: ClassificationResult,
    category: Category,
    ctx: EmailContext,
    settings: Settings,
    draft_body: str = "",
) -> list[Candidate]:
    """Candidate actions for `category` (the effective one, which may differ from the model's)."""
    candidates: list[Candidate] = []
    for action_type in CANDIDATE_ACTIONS[category]:
        candidate: Candidate | None = None
        if action_type is ActionType.LABEL_EMAIL:
            label = f"{settings.gmail_label_prefix}/{LABEL_NAMES[category]}"
            candidate = Candidate(action_type, LabelPayload(label=label))
        elif action_type is ActionType.CREATE_REPLY_DRAFT:
            candidate = _draft(ctx, draft_body)
        elif isinstance(result, InvoiceClassification):
            candidate = _invoice(result, settings)
        elif isinstance(result, SupportClassification):
            candidate = _ticket(result, ctx)
        elif isinstance(result, MeetingClassification):
            candidate = _hold(result, ctx, settings)
        elif isinstance(result, SalesLeadClassification):
            candidate = _lead(result, settings)
        if candidate:
            candidates.append(candidate)
    return candidates
