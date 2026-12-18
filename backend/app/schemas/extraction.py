"""Category-specific extraction schemas (a discriminated union on `category`).

Every extracted field carries a value, a confidence in [0, 1] and evidence: one or
more exact quotes from the email that support the value.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.db.enums import Category, Urgency


class FieldKind(StrEnum):
    """How the evidence check validates a field."""

    VERBATIM = "verbatim"  # value must appear inside its evidence
    SUMMARY = "summary"  # free text; evidence must exist in the email
    AMOUNT = "amount"  # number parseable from evidence
    INTEGER_DURATION = "duration"  # minutes parseable from evidence
    DATE = "date"  # date parseable from evidence
    DATETIME_LIST = "datetime_list"  # each datetime representable in evidence
    CURRENCY = "currency"  # ISO code or symbol present in evidence
    ENUM = "enum"  # evidence must exist in the email
    ITEM_LIST = "item_list"  # each item must appear in the email


class ExtractedField[T](BaseModel):
    """One extracted value with its confidence and supporting evidence spans."""

    model_config = ConfigDict(frozen=True)

    value: T | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)

    @property
    def present(self) -> bool:
        """True when the field holds a usable value."""
        return self.value is not None and self.value != []


def _empty() -> Any:
    return Field(default_factory=ExtractedField)


class CurrencyCode(StrEnum):
    """ISO 4217 codes MailPilot recognises (extend as needed)."""

    INR = "INR"
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    AED = "AED"
    SGD = "SGD"
    AUD = "AUD"
    CAD = "CAD"
    JPY = "JPY"


class InvoiceFields(BaseModel):
    """Fields extracted from an invoice."""

    vendor_name: ExtractedField[str] = _empty()
    invoice_number: ExtractedField[str] = _empty()
    amount: ExtractedField[Decimal] = _empty()
    currency: ExtractedField[CurrencyCode] = _empty()
    invoice_date: ExtractedField[date] = _empty()
    due_date: ExtractedField[date] = _empty()
    gst_number: ExtractedField[str] = _empty()
    line_items: ExtractedField[list[str]] = _empty()


class SupportFields(BaseModel):
    """Fields extracted from a support request."""

    customer_name: ExtractedField[str] = _empty()
    customer_email: ExtractedField[EmailStr] = _empty()
    product: ExtractedField[str] = _empty()
    issue_summary: ExtractedField[str] = _empty()
    urgency: ExtractedField[Urgency] = _empty()


class MeetingFields(BaseModel):
    """Fields extracted from a meeting request."""

    proposed_times: ExtractedField[list[datetime]] = _empty()
    duration_minutes: ExtractedField[int] = _empty()
    attendees: ExtractedField[list[str]] = _empty()
    topic: ExtractedField[str] = _empty()

    @field_validator("proposed_times")
    @classmethod
    def _require_timezone(
        cls, value: ExtractedField[list[datetime]]
    ) -> ExtractedField[list[datetime]]:
        for item in value.value or []:
            if item.tzinfo is None:
                raise ValueError("proposed_times must include a timezone offset")
        return value


class SalesLeadFields(BaseModel):
    """Fields extracted from a sales lead."""

    contact_name: ExtractedField[str] = _empty()
    contact_email: ExtractedField[EmailStr] = _empty()
    company: ExtractedField[str] = _empty()
    need: ExtractedField[str] = _empty()
    budget: ExtractedField[str] = _empty()
    timeline: ExtractedField[str] = _empty()


class OtherFields(BaseModel):
    """`other` carries no extracted fields."""


class _ClassificationBase(BaseModel):
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = Field(default="", max_length=200)
    injection_suspected: bool = False
    injection_reasons: list[str] = Field(default_factory=list)


class InvoiceClassification(_ClassificationBase):
    """Classification result for invoices."""

    category: Literal[Category.INVOICE] = Category.INVOICE
    fields: InvoiceFields = Field(default_factory=InvoiceFields)


class SupportClassification(_ClassificationBase):
    """Classification result for support requests."""

    category: Literal[Category.SUPPORT_REQUEST] = Category.SUPPORT_REQUEST
    fields: SupportFields = Field(default_factory=SupportFields)


class MeetingClassification(_ClassificationBase):
    """Classification result for meeting requests."""

    category: Literal[Category.MEETING_REQUEST] = Category.MEETING_REQUEST
    fields: MeetingFields = Field(default_factory=MeetingFields)


class SalesLeadClassification(_ClassificationBase):
    """Classification result for sales leads."""

    category: Literal[Category.SALES_LEAD] = Category.SALES_LEAD
    fields: SalesLeadFields = Field(default_factory=SalesLeadFields)


class OtherClassification(_ClassificationBase):
    """Classification result for everything else."""

    category: Literal[Category.OTHER] = Category.OTHER
    fields: OtherFields = Field(default_factory=OtherFields)


ClassificationResult = Annotated[
    InvoiceClassification
    | SupportClassification
    | MeetingClassification
    | SalesLeadClassification
    | OtherClassification,
    Field(discriminator="category"),
]

FIELDS_MODEL: dict[Category, type[BaseModel]] = {
    Category.INVOICE: InvoiceFields,
    Category.SUPPORT_REQUEST: SupportFields,
    Category.MEETING_REQUEST: MeetingFields,
    Category.SALES_LEAD: SalesLeadFields,
    Category.OTHER: OtherFields,
}

FIELD_KINDS: dict[Category, dict[str, FieldKind]] = {
    Category.INVOICE: {
        "vendor_name": FieldKind.VERBATIM,
        "invoice_number": FieldKind.VERBATIM,
        "amount": FieldKind.AMOUNT,
        "currency": FieldKind.CURRENCY,
        "invoice_date": FieldKind.DATE,
        "due_date": FieldKind.DATE,
        "gst_number": FieldKind.VERBATIM,
        "line_items": FieldKind.ITEM_LIST,
    },
    Category.SUPPORT_REQUEST: {
        "customer_name": FieldKind.VERBATIM,
        "customer_email": FieldKind.VERBATIM,
        "product": FieldKind.VERBATIM,
        "issue_summary": FieldKind.SUMMARY,
        "urgency": FieldKind.ENUM,
    },
    Category.MEETING_REQUEST: {
        "proposed_times": FieldKind.DATETIME_LIST,
        "duration_minutes": FieldKind.INTEGER_DURATION,
        "attendees": FieldKind.ITEM_LIST,
        "topic": FieldKind.SUMMARY,
    },
    Category.SALES_LEAD: {
        "contact_name": FieldKind.VERBATIM,
        "contact_email": FieldKind.VERBATIM,
        "company": FieldKind.VERBATIM,
        "need": FieldKind.SUMMARY,
        "budget": FieldKind.SUMMARY,
        "timeline": FieldKind.SUMMARY,
    },
    Category.OTHER: {},
}

LIST_FIELDS = {"line_items", "proposed_times", "attendees"}
