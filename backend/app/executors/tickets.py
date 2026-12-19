"""create_ticket: a row in the internal tickets table."""

from __future__ import annotations

from app.db.enums import TicketStatus
from app.db.models import Ticket
from app.executors.base import ExecutionContext, ExecutionResult, Executor
from app.schemas.actions import TicketPayload


class TicketExecutor(Executor[TicketPayload]):
    """Runs inside the caller's transaction, so it commits together with its execution row."""

    def execute(self, ctx: ExecutionContext, payload: TicketPayload) -> ExecutionResult:
        """Insert an open ticket."""
        ticket = Ticket(
            email_id=ctx.email_id,
            title=payload.title,
            customer=payload.customer_email or payload.customer_name,
            product=payload.product,
            summary=payload.summary,
            urgency=payload.urgency,
        )
        ctx.session.add(ticket)
        ctx.session.flush()
        return ExecutionResult(str(ticket.id), {"ticket_id": ticket.id})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Close the ticket (kept for the record)."""
        ticket = ctx.session.get(Ticket, int(result.external_ref))
        if ticket:
            ticket.status = TicketStatus.CLOSED
            ctx.session.flush()
