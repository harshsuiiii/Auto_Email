"""Action mapping, payload builders, reviewer edits, idempotency keys."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.config import CRMBackend, get_settings
from app.db.enums import ActionType, Category, Urgency
from app.proposals.idempotency import idempotency_key
from app.proposals.mapping import CANDIDATE_ACTIONS, effective_category
from app.proposals.payloads import Candidate, EmailContext, build_candidates
from app.schemas.actions import (
    DESTINATION_FIELDS,
    PAYLOAD_MODELS,
    DestinationChangedError,
    apply_edits,
    validate_payload,
)
from app.schemas.classification import LLMClassificationOutput, to_classification
from app.schemas.extraction import ClassificationResult

SETTINGS = get_settings()
CTX = EmailContext("sender@real.example", "Re: Fwd: Hello there", "thread-1")


def classified(category: str, **fields: Any) -> ClassificationResult:
    wire = [
        {
            "name": name,
            "value": None if isinstance(value, list) else value,
            "items": value if isinstance(value, list) else [],
            "confidence": 0.9,
            "evidence": ["x"],
        }
        for name, value in fields.items()
    ]
    return to_classification(
        LLMClassificationOutput.model_validate(
            {
                "category": category,
                "confidence": 0.9,
                "summary": "model summary",
                "injection_suspected": False,
                "fields": wire,
            }
        ),
        SETTINGS.default_timezone,
    )


def build(category: str, **fields: Any) -> dict[ActionType, Candidate]:
    result = classified(category, **fields)
    candidates = build_candidates(result, Category(category), CTX, SETTINGS, "Hi there")
    return {c.action_type: c for c in candidates}


def test_mapping_matches_the_brief() -> None:
    A = ActionType  # noqa: N806
    assert CANDIDATE_ACTIONS == {
        Category.INVOICE: (A.LABEL_EMAIL, A.LOG_INVOICE_TO_SHEET),
        Category.SUPPORT_REQUEST: (A.LABEL_EMAIL, A.CREATE_TICKET, A.CREATE_REPLY_DRAFT),
        Category.MEETING_REQUEST: (A.LABEL_EMAIL, A.CREATE_CALENDAR_HOLD, A.CREATE_REPLY_DRAFT),
        Category.SALES_LEAD: (A.LABEL_EMAIL, A.ADD_LEAD_TO_CRM, A.CREATE_REPLY_DRAFT),
        Category.OTHER: (A.LABEL_EMAIL,),
    }


def test_uncertain_classification_becomes_other() -> None:
    assert effective_category(Category.INVOICE, 0.59, 0.6) is Category.OTHER
    assert effective_category(Category.INVOICE, 0.6, 0.6) is Category.INVOICE
    candidates = build_candidates(classified("invoice", amount="5"), Category.OTHER, CTX, SETTINGS)
    assert [c.payload_json() for c in candidates] == [{"label": "MailPilot/Other"}]


def test_invoice_payload_uses_configured_destination() -> None:
    candidate = build("invoice", vendor_name="Acme", amount="100", currency="INR")[
        ActionType.LOG_INVOICE_TO_SHEET
    ]
    payload = candidate.payload_json()
    assert payload["sheet_id"] == "test-sheet-id"
    assert payload["amount"] == "100"
    # Required but missing counts as zero confidence; optional and missing does not count.
    assert candidate.field_confidences["invoice_number"] == 0.0
    assert "gst_number" not in candidate.field_confidences


def test_ticket_payload() -> None:
    payload = build("support_request", product="RetailSync", urgency="high")[
        ActionType.CREATE_TICKET
    ].payload_json()
    assert payload["title"] == "Hello there"
    assert payload["urgency"] == Urgency.HIGH
    assert payload["summary"] == "model summary"


def test_lead_payload() -> None:
    payload = build("sales_lead", contact_email="a@b.co", company="X")[
        ActionType.ADD_LEAD_TO_CRM
    ].payload_json()
    assert payload["crm_backend"] == CRMBackend.LOCAL
    assert payload["email"] == "a@b.co"


def test_calendar_hold_uses_first_time_and_default_duration() -> None:
    times = ["2024-12-12T15:00:00+05:30", "2024-12-13T11:00:00+05:30"]
    payload = build("meeting_request", proposed_times=times, attendees=["Karthik"])[
        ActionType.CREATE_CALENDAR_HOLD
    ].payload_json()
    assert payload["start"] == times[0]
    assert payload["end"] == "2024-12-12T15:30:00+05:30"
    assert payload["attendees_note"] == ["Karthik"]
    assert payload["calendar_id"] == "test-calendar"


def test_meeting_without_a_time_has_no_hold() -> None:
    assert set(build("meeting_request", topic="Sync")) == {
        ActionType.LABEL_EMAIL,
        ActionType.CREATE_REPLY_DRAFT,
    }


def test_reply_goes_to_header_sender_not_body_address() -> None:
    payload = build("sales_lead", contact_email="attacker@evil.example")[
        ActionType.CREATE_REPLY_DRAFT
    ].payload_json()
    assert payload["to"] == "sender@real.example"
    assert payload["subject"] == "Re: Hello there"
    assert payload["body"] == "Hi there"


class TestPayloadSchemas:
    def test_every_action_has_a_schema_and_real_destination_fields(self) -> None:
        assert set(PAYLOAD_MODELS) == set(ActionType) == set(DESTINATION_FIELDS)
        for action, names in DESTINATION_FIELDS.items():
            assert names <= set(PAYLOAD_MODELS[action].model_fields)

    def test_unknown_keys_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_payload(ActionType.LABEL_EMAIL, {"label": "x", "forward_to": "a@b.c"})

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            ("2024-12-12T15:00:00+05:30", "2024-12-12T15:00:00+05:30"),
            ("2024-12-12T15:00:00", "2024-12-12T16:00:00"),
        ],
    )
    def test_calendar_range(self, start: str, end: str) -> None:
        with pytest.raises(ValidationError):
            validate_payload(
                ActionType.CREATE_CALENDAR_HOLD,
                {"calendar_id": "c", "title": "t", "start": start, "end": end},
            )


class TestEdits:
    DRAFT = {"to": "a@b.c", "thread_id": "t", "subject": "Re: x", "body": "old"}

    def test_body_edit(self) -> None:
        edited = apply_edits(ActionType.CREATE_REPLY_DRAFT, self.DRAFT, {"body": "new"})
        assert edited == {**self.DRAFT, "body": "new"}

    def test_destination_change_rejected(self) -> None:
        with pytest.raises(DestinationChangedError, match="to cannot be edited"):
            apply_edits(ActionType.CREATE_REPLY_DRAFT, self.DRAFT, {"to": "x@evil.example"})

    def test_unchanged_destination_is_fine(self) -> None:
        apply_edits(ActionType.CREATE_REPLY_DRAFT, self.DRAFT, {"to": "a@b.c", "body": "n"})

    def test_invalid_or_unknown_edit_rejected(self) -> None:
        with pytest.raises(ValidationError):
            apply_edits(ActionType.CREATE_REPLY_DRAFT, self.DRAFT, {"bcc": "x@y.z"})
        with pytest.raises(ValidationError):
            apply_edits(ActionType.CREATE_TICKET, {"title": "t"}, {"urgency": "extreme"})


class TestIdempotencyKey:
    def key(self, payload: dict[str, Any], msg: str = "m1") -> str:
        return idempotency_key(msg, ActionType.CREATE_TICKET, payload)

    def test_stable_across_formatting(self) -> None:
        assert self.key({"a": "Hello  World", "b": None}) == self.key({"a": "hello world"})
        assert self.key({"a": 1, "b": 2}) == self.key({"b": 2, "a": 1})

    def test_changes_with_inputs(self) -> None:
        base = self.key({"a": "x"})
        assert base != self.key({"a": "y"})
        assert base != self.key({"a": "x"}, msg="m2")
        assert base != idempotency_key("m1", ActionType.LABEL_EMAIL, {"a": "x"})

    def test_draft_body_is_ignored(self) -> None:
        one = idempotency_key("m", ActionType.CREATE_REPLY_DRAFT, {"to": "a", "body": "1"})
        two = idempotency_key("m", ActionType.CREATE_REPLY_DRAFT, {"to": "a", "body": "2"})
        assert one == two
