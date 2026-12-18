"""Typed payloads, one per action type. Destination fields come from config or headers only."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import CRMBackend
from app.db.enums import ActionType, Urgency


class ActionPayload(BaseModel):
    """Base payload: unknown keys are rejected so nothing extra can be smuggled in."""

    model_config = ConfigDict(extra="forbid")


class LabelPayload(ActionPayload):
    """Apply a Gmail label."""

    label: str = Field(min_length=1, max_length=225)


class InvoiceSheetPayload(ActionPayload):
    """Append one invoice row to the configured Google Sheet."""

    sheet_id: str
    sheet_range: str
    vendor_name: str | None = Field(default=None, max_length=255)
    invoice_number: str | None = Field(default=None, max_length=100)
    amount: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    invoice_date: date | None = None
    due_date: date | None = None
    gst_number: str | None = Field(default=None, max_length=20)
    line_items: list[str] = Field(default_factory=list, max_length=100)


class TicketPayload(ActionPayload):
    """Create an internal support ticket."""

    title: str = Field(min_length=1, max_length=255)
    customer_name: str | None = Field(default=None, max_length=255)
    customer_email: str | None = Field(default=None, max_length=320)
    product: str | None = Field(default=None, max_length=255)
    summary: str = Field(default="", max_length=2000)
    urgency: Urgency = Urgency.MEDIUM


class LeadPayload(ActionPayload):
    """Add a sales lead to the configured CRM."""

    crm_backend: CRMBackend
    name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    company: str | None = Field(default=None, max_length=255)
    need: str | None = Field(default=None, max_length=2000)
    budget: str | None = Field(default=None, max_length=255)
    timeline: str | None = Field(default=None, max_length=255)


class CalendarHoldPayload(ActionPayload):
    """Create a tentative calendar event. Attendees are notes only; nobody is invited."""

    calendar_id: str
    title: str = Field(min_length=1, max_length=255)
    start: datetime
    end: datetime
    attendees_note: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _check_range(self) -> CalendarHoldPayload:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("start and end need a timezone")
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class ReplyDraftPayload(ActionPayload):
    """Save a Gmail draft addressed to the original sender."""

    to: str
    thread_id: str | None = None
    subject: str = Field(max_length=500)
    body: str = Field(default="", max_length=10000)


class NoActionPayload(ActionPayload):
    """Nothing to do."""


PAYLOAD_MODELS: dict[ActionType, type[ActionPayload]] = {
    ActionType.LABEL_EMAIL: LabelPayload,
    ActionType.LOG_INVOICE_TO_SHEET: InvoiceSheetPayload,
    ActionType.CREATE_TICKET: TicketPayload,
    ActionType.ADD_LEAD_TO_CRM: LeadPayload,
    ActionType.CREATE_CALENDAR_HOLD: CalendarHoldPayload,
    ActionType.CREATE_REPLY_DRAFT: ReplyDraftPayload,
    ActionType.NO_ACTION: NoActionPayload,
}

# Where an action writes to. Reviewers can edit everything else, never these.
DESTINATION_FIELDS: dict[ActionType, frozenset[str]] = {
    ActionType.LABEL_EMAIL: frozenset({"label"}),
    ActionType.LOG_INVOICE_TO_SHEET: frozenset({"sheet_id", "sheet_range"}),
    ActionType.CREATE_TICKET: frozenset(),
    ActionType.ADD_LEAD_TO_CRM: frozenset({"crm_backend"}),
    ActionType.CREATE_CALENDAR_HOLD: frozenset({"calendar_id"}),
    ActionType.CREATE_REPLY_DRAFT: frozenset({"to", "thread_id"}),
    ActionType.NO_ACTION: frozenset(),
}


def validate_payload(action_type: ActionType, payload: dict[str, Any]) -> ActionPayload:
    """Validate a raw payload against the schema for `action_type`."""
    return PAYLOAD_MODELS[action_type].model_validate(payload)


class DestinationChangedError(ValueError):
    """An edit tried to change where an action writes to."""


def apply_edits(
    action_type: ActionType, original: dict[str, Any], edits: dict[str, Any]
) -> dict[str, Any]:
    """Merge reviewer edits into a payload and re-validate it.

    Raises `DestinationChangedError` if a destination field would change, and
    `pydantic.ValidationError` for unknown or malformed fields.
    """
    for name in DESTINATION_FIELDS[action_type]:
        if name in edits and edits[name] != original.get(name):
            raise DestinationChangedError(f"{name} cannot be edited")
    merged = validate_payload(action_type, {**original, **edits})
    return merged.model_dump(mode="json")
