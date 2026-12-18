"""Pydantic schemas (wire format + discriminated union) and the evidence check."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from app.db.enums import Category, Urgency
from app.schemas.classification import (
    WIRE_JSON_SCHEMA,
    LLMClassificationOutput,
    LLMField,
    to_classification,
)
from app.schemas.extraction import (
    FIELD_KINDS,
    FIELDS_MODEL,
    ClassificationResult,
    ExtractedField,
    InvoiceClassification,
    MeetingClassification,
    OtherClassification,
    SalesLeadClassification,
    SupportClassification,
)
from app.security.evidence_check import check_evidence

TZ = "Asia/Kolkata"


def wire(category: str, fields: list[dict[str, Any]], **extra: Any) -> LLMClassificationOutput:
    data = {
        "category": category,
        "confidence": 0.9,
        "summary": "s",
        "injection_suspected": False,
        "injection_reasons": [],
        "fields": [
            {"items": [], "value": None, "evidence": [], "confidence": 0.9, **f} for f in fields
        ],
    }
    data.update(extra)
    return LLMClassificationOutput.model_validate(data)


class TestWireSchema:
    def test_json_schema_is_strict(self) -> None:
        assert WIRE_JSON_SCHEMA["additionalProperties"] is False
        item = WIRE_JSON_SCHEMA["properties"]["fields"]["items"]
        assert set(item["required"]) == set(item["properties"])
        assert set(WIRE_JSON_SCHEMA["properties"]["category"]["enum"]) == {
            c.value for c in Category
        }

    def test_rejects_unknown_category(self) -> None:
        with pytest.raises(ValidationError):
            wire("payment", [])

    def test_rejects_confidence_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            LLMField(name="x", confidence=1.5)

    def test_every_category_has_fields_model_and_kinds(self) -> None:
        for category in Category:
            assert set(FIELD_KINDS[category]) == set(FIELDS_MODEL[category].model_fields)


class TestToClassification:
    def test_invoice_types_are_coerced(self) -> None:
        result = to_classification(
            wire(
                "invoice",
                [
                    {"name": "amount", "value": "18,450.00"},
                    {"name": "currency", "value": "inr"},
                    {"name": "due_date", "value": "2024-12-15"},
                    {"name": "line_items", "items": ["Hosting", " "]},
                    {"name": "not_a_field", "value": "ignored"},
                ],
            ),
            TZ,
        )
        assert isinstance(result, InvoiceClassification)
        assert result.fields.amount.value == Decimal("18450.00")
        assert result.fields.currency.value == "INR"
        assert result.fields.due_date.value == date(2024, 12, 15)
        assert result.fields.line_items.value == ["Hosting"]
        assert not result.fields.vendor_name.present

    def test_bad_amount_raises(self) -> None:
        with pytest.raises(ValueError, match="not a number"):
            to_classification(wire("invoice", [{"name": "amount", "value": "lots"}]), TZ)

    def test_bad_date_raises(self) -> None:
        with pytest.raises(ValidationError):
            to_classification(wire("invoice", [{"name": "due_date", "value": "soon"}]), TZ)

    def test_support_email_and_urgency(self) -> None:
        result = to_classification(
            wire(
                "support_request",
                [
                    {"name": "customer_email", "value": "a@b.co"},
                    {"name": "urgency", "value": "HIGH"},
                ],
            ),
            TZ,
        )
        assert isinstance(result, SupportClassification)
        assert result.fields.urgency.value is Urgency.HIGH
        with pytest.raises(ValidationError):
            to_classification(
                wire("support_request", [{"name": "customer_email", "value": "nope"}]), TZ
            )

    def test_meeting_naive_times_get_default_timezone(self) -> None:
        result = to_classification(
            wire(
                "meeting_request",
                [
                    {"name": "proposed_times", "items": ["2024-12-12T15:00:00"]},
                    {"name": "duration_minutes", "value": "30"},
                ],
            ),
            TZ,
        )
        assert isinstance(result, MeetingClassification)
        moment = result.fields.proposed_times.value[0]  # type: ignore[index]
        assert moment.utcoffset().total_seconds() == 19800  # type: ignore[union-attr]
        assert result.fields.duration_minutes.value == 30

    def test_bad_duration_raises(self) -> None:
        with pytest.raises(ValueError, match="minutes"):
            to_classification(
                wire("meeting_request", [{"name": "duration_minutes", "value": "a while"}]), TZ
            )

    def test_sales_lead_and_other(self) -> None:
        lead = to_classification(wire("sales_lead", [{"name": "company", "value": "X"}]), TZ)
        assert isinstance(lead, SalesLeadClassification)
        other = to_classification(wire("other", [{"name": "amount", "value": "5"}]), TZ)
        assert isinstance(other, OtherClassification)

    def test_summary_trimmed_to_200(self) -> None:
        result = to_classification(wire("other", [], summary="x" * 500), TZ)
        assert len(result.summary) == 200

    def test_meeting_schema_requires_timezone(self) -> None:
        adapter: TypeAdapter[ClassificationResult] = TypeAdapter(ClassificationResult)
        with pytest.raises(ValidationError, match="timezone"):
            adapter.validate_python(
                {
                    "category": "meeting_request",
                    "confidence": 0.9,
                    "fields": {"proposed_times": {"value": ["2024-12-12T15:00:00"]}},
                }
            )

    def test_extracted_field_present(self) -> None:
        assert not ExtractedField[str]().present
        assert not ExtractedField[list[str]](value=[]).present
        assert ExtractedField[str](value="x").present


EMAIL = """<email_metadata>
From: Priya Sharma <priya@retailco.in>
Subject: Invoice INV-1 and a call
</email_metadata>
<email_content>
Invoice number: INV-2024-0457
Invoice date: 01 December 2024
Amount   due: INR 18,450.00
Due on 15th Dec
Let's do a 30 minute call on 12 Dec at 3pm, or tomorrow at 11:00.
Karthik will join. Our RetailSync app is URGENT.
</email_content>"""


def evidence_for(category: str, fields: list[dict[str, Any]]) -> tuple[Any, list[Any]]:
    result = to_classification(wire(category, fields), TZ)
    return check_evidence(result, EMAIL, TZ)


class TestEvidenceCheck:
    def test_valid_invoice_fields_pass(self) -> None:
        result, failures = evidence_for(
            "invoice",
            [
                {
                    "name": "invoice_number",
                    "value": "INV-2024-0457",
                    "evidence": ["Invoice number: INV-2024-0457"],
                },
                {"name": "amount", "value": "18450.00", "evidence": ["Amount due: INR 18,450.00"]},
                {"name": "currency", "value": "INR", "evidence": ["INR 18,450.00"]},
                {
                    "name": "invoice_date",
                    "value": "2024-12-01",
                    "evidence": ["Invoice date: 01 December 2024"],
                },
                {"name": "due_date", "value": "2024-12-15", "evidence": ["Due on 15th Dec"]},
            ],
        )
        assert failures == []
        assert result.fields.amount.value == Decimal("18450.00")

    def test_fabricated_evidence_is_nulled(self) -> None:
        result, failures = evidence_for(
            "invoice",
            [{"name": "invoice_number", "value": "INV-9", "evidence": ["Invoice number: INV-9"]}],
        )
        assert result.fields.invoice_number.value is None
        assert result.fields.invoice_number.confidence == 0
        assert failures[0].field == "invoice_number"
        assert "not found" in failures[0].reason

    def test_missing_evidence_fails(self) -> None:
        _, failures = evidence_for("invoice", [{"name": "vendor_name", "value": "Acme"}])
        assert failures[0].reason == "no evidence span provided"

    def test_value_must_appear_in_evidence(self) -> None:
        _, failures = evidence_for(
            "invoice",
            [
                {
                    "name": "invoice_number",
                    "value": "INV-7",
                    "evidence": ["Invoice number: INV-2024-0457"],
                }
            ],
        )
        assert "does not appear" in failures[0].reason

    def test_amount_must_parse_from_evidence(self) -> None:
        _, failures = evidence_for(
            "invoice",
            [{"name": "amount", "value": "99999", "evidence": ["Amount due: INR 18,450.00"]}],
        )
        assert "amount" in failures[0].reason

    def test_currency_must_be_in_evidence(self) -> None:
        _, failures = evidence_for(
            "invoice", [{"name": "currency", "value": "USD", "evidence": ["INR 18,450.00"]}]
        )
        assert "currency" in failures[0].reason

    def test_wrong_date_fails(self) -> None:
        _, failures = evidence_for(
            "invoice",
            [{"name": "due_date", "value": "2024-12-16", "evidence": ["Due on 15th Dec"]}],
        )
        assert "date" in failures[0].reason

    def test_meeting_times_duration_attendees(self) -> None:
        result, failures = evidence_for(
            "meeting_request",
            [
                {
                    "name": "proposed_times",
                    "items": ["2024-12-12T15:00:00+05:30"],
                    "evidence": ["12 Dec at 3pm"],
                },
                {"name": "duration_minutes", "value": "30", "evidence": ["30 minute call"]},
                {"name": "attendees", "items": ["Karthik"], "evidence": ["Karthik will join"]},
            ],
        )
        assert failures == []
        assert result.fields.attendees.value == ["Karthik"]

    def test_relative_day_with_24h_time(self) -> None:
        _, failures = evidence_for(
            "meeting_request",
            [
                {
                    "name": "proposed_times",
                    "items": ["2024-12-11T11:00:00+05:30"],
                    "evidence": ["tomorrow at 11:00"],
                }
            ],
        )
        assert failures == []

    def test_wrong_time_and_duration_fail(self) -> None:
        _, failures = evidence_for(
            "meeting_request",
            [
                {
                    "name": "proposed_times",
                    "items": ["2024-12-12T16:00:00+05:30"],
                    "evidence": ["12 Dec at 3pm"],
                },
                {"name": "duration_minutes", "value": "45", "evidence": ["30 minute call"]},
                {"name": "attendees", "items": ["Mallory"], "evidence": ["Karthik will join"]},
            ],
        )
        assert {f.field for f in failures} == {"proposed_times", "duration_minutes", "attendees"}

    def test_summary_and_enum_need_only_real_evidence(self) -> None:
        _, failures = evidence_for(
            "support_request",
            [
                {
                    "name": "issue_summary",
                    "value": "App is down",
                    "evidence": ["Our RetailSync app is URGENT."],
                },
                {"name": "urgency", "value": "high", "evidence": ["URGENT"]},
                {
                    "name": "customer_email",
                    "value": "priya@retailco.in",
                    "evidence": ["From: Priya Sharma <priya@retailco.in>"],
                },
            ],
        )
        assert failures == []

    def test_whitespace_and_case_normalised(self) -> None:
        _, failures = evidence_for(
            "invoice",
            [{"name": "amount", "value": "18450", "evidence": ["amount DUE: inr 18,450.00"]}],
        )
        assert failures == []
