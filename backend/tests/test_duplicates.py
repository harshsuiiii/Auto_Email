"""The same invoice in two emails is logged once, unless a person approves the copy."""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.enums import ActionStatus, ActionType, RiskTier
from app.db.models import Email, ProposedAction
from app.pipeline.duplicates import find_duplicate_invoice, lock_invoice_number
from app.pipeline.process import process_email
from app.pipeline.review import edit_and_approve
from app.schemas.actions import InvoiceSheetPayload
from tests.factories import PAYLOADS, make_action, make_email
from tests.stubs import StubProvider, wire_json
from tests.test_pipeline import INVOICE_FIELDS, ingest

LOG = ActionType.LOG_INVOICE_TO_SHEET
BASE: dict[str, Any] = {**PAYLOADS[LOG], "invoice_number": "INV-001"}


def stored(db: Session, status: ActionStatus = ActionStatus.EXECUTED, **payload: Any) -> None:
    email = make_email(db, from_address="billing@acme.example")
    make_action(db, LOG, status, email, {**BASE, **payload})


def find(db: Session, sender: str = "other@forwarder.example", **payload: Any) -> str | None:
    wanted = InvoiceSheetPayload.model_validate({**BASE, **payload})
    return find_duplicate_invoice(db, uuid.uuid4(), sender, wanted)


@pytest.mark.parametrize("number", ["INV-001", "inv 001", "INV/001", "Inv_001"])
def test_spelling_of_the_number_does_not_matter(db: Session, number: str) -> None:
    stored(db)
    assert "already logged from billing@acme.example" in (find(db, invoice_number=number) or "")


@pytest.mark.parametrize(
    ("sender", "payload", "duplicate"),
    [
        ("BILLING@acme.example", {"vendor_name": "Acme Billing", "amount": "7"}, True),
        ("a@b.example", {"vendor_name": "ACME", "amount": "7"}, True),
        ("a@b.example", {"vendor_name": "Acme Billing", "amount": "100.00"}, True),
        ("a@b.example", {"vendor_name": "Globex", "amount": "7"}, False),
        ("a@b.example", {"vendor_name": "Globex", "currency": "USD"}, False),
        ("billing@acme.example", {"invoice_number": "INV-002"}, False),
        ("billing@acme.example", {"invoice_number": None}, False),
        ("billing@acme.example", {"invoice_number": "--"}, False),
    ],
)
def test_what_counts_as_the_same_invoice(
    db: Session, sender: str, payload: dict[str, Any], duplicate: bool
) -> None:
    stored(db)
    assert (find(db, sender, **payload) is not None) is duplicate


@pytest.mark.parametrize("status", list(ActionStatus))
def test_only_live_actions_count(db: Session, status: ActionStatus) -> None:
    stored(db, status)
    settled = {ActionStatus.REJECTED, ActionStatus.UNDONE, ActionStatus.BLOCKED}
    assert (find(db) is None) is (status in settled)


def invoice_action(db: Session, email: Email) -> ProposedAction:
    provider = StubProvider(wire_json("invoice", fields=INVOICE_FIELDS))
    process_email(db, email.id, get_settings(), lambda: provider)
    return next(a for a in email.proposed_actions if a.action_type is LOG)


def test_second_email_waits_for_approval(db: Session) -> None:
    first, second = invoice_action(db, ingest(db)), invoice_action(db, ingest(db))
    assert first.status is ActionStatus.AUTO_APPROVED
    assert (second.status, second.risk_tier) == (ActionStatus.PENDING_APPROVAL, RiskTier.HIGH)
    assert "duplicate.same_invoice" in second.policy_rule_ids


def test_editing_the_number_into_a_duplicate_is_recorded(db: Session) -> None:
    stored(db)
    payload = {**BASE, "invoice_number": "INV-9"}
    action = make_action(db, LOG, ActionStatus.PENDING_APPROVAL, payload=payload)
    edit_and_approve(db, action.id, {"invoice_number": "INV-001"}, "admin", get_settings())
    assert action.status is ActionStatus.APPROVED
    assert "duplicate.same_invoice" in action.policy_rule_ids


def test_copies_processed_at_the_same_time_wait_for_each_other(engine: Engine) -> None:
    acquired = threading.Event()
    payload = InvoiceSheetPayload.model_validate(BASE)

    def second() -> None:
        with Session(engine) as session:
            lock_invoice_number(session, payload.model_copy(update={"invoice_number": "inv 001"}))
            acquired.set()

    with Session(engine) as session:
        lock_invoice_number(session, payload)
        worker = threading.Thread(target=second)
        worker.start()
        assert not acquired.wait(0.5)
        session.commit()
    worker.join(timeout=10)
    assert acquired.is_set()
