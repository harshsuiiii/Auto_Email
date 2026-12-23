"""Find an invoice that already arrived in another email, such as a reminder or a forward."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Numeric, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from app.db.enums import ActionStatus, ActionType
from app.db.models import Email, ProposedAction
from app.schemas.actions import InvoiceSheetPayload

# These will not add a row to the sheet, so they do not count.
_SETTLED = (ActionStatus.REJECTED, ActionStatus.UNDONE, ActionStatus.BLOCKED)


def _normalized(value: Any) -> Any:
    """Letters and digits only, lowercase: "INV-001" and "inv 001" are the same invoice."""
    return func.regexp_replace(func.lower(value), r"\W|_", "", "g")


def lock_invoice_number(session: Session, payload: InvoiceSheetPayload) -> None:
    """Make emails with the same invoice number wait for each other until commit.

    Without it, two copies processed at the same moment would not see each other.
    """
    if payload.invoice_number:
        key = func.hashtextextended(_normalized(payload.invoice_number), 0)
        session.execute(select(func.pg_advisory_xact_lock(key)))


def find_duplicate_invoice(
    session: Session, email_id: uuid.UUID, from_address: str, payload: InvoiceSheetPayload
) -> str | None:
    """Describe an earlier copy of this invoice from another email, or return None.

    The invoice number has to match, plus the sender, the vendor or the amount. Vendors
    choose their own numbers, so two of them can both send an invoice "001".
    """
    number = payload.invoice_number
    if not number or not any(ch.isalnum() for ch in number):
        return None
    stored = ProposedAction.payload
    same_origin = [func.lower(Email.from_address) == from_address.lower()]
    if payload.vendor_name:
        vendor = _normalized(payload.vendor_name)
        same_origin.append(_normalized(stored["vendor_name"].astext) == vendor)
    if payload.amount is not None:
        same_origin.append(
            and_(
                cast(stored["amount"].astext, Numeric) == payload.amount,
                stored["currency"].astext == payload.currency,
            )
        )
    found = session.execute(
        select(Email.from_address, Email.received_at, ProposedAction.status)
        .join(Email, Email.id == ProposedAction.email_id)
        .where(
            ProposedAction.action_type == ActionType.LOG_INVOICE_TO_SHEET,
            ProposedAction.email_id != email_id,
            ProposedAction.status.not_in(_SETTLED),
            _normalized(stored["invoice_number"].astext) == _normalized(number),
            or_(*same_origin),
        )
        .order_by(Email.received_at)
        .limit(1)
    ).first()
    if found is None:
        return None
    sender, received_at, status = found
    state = "was already logged" if status is ActionStatus.EXECUTED else "is already in progress"
    return f"invoice {number} {state} from {sender}'s email of {received_at:%d %b %Y}"
