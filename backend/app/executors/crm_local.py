"""add_lead_to_crm with CRM_BACKEND=local: a row in crm_leads_local."""

from __future__ import annotations

import uuid

from app.db.models import CRMLeadLocal
from app.executors.base import ExecutionContext, ExecutionResult, Executor
from app.schemas.actions import LeadPayload


class LocalCRMExecutor(Executor[LeadPayload]):
    """Runs inside the caller's transaction, like the ticket executor."""

    def execute(self, ctx: ExecutionContext, payload: LeadPayload) -> ExecutionResult:
        """Insert the lead."""
        lead = CRMLeadLocal(
            email_id=ctx.email_id,
            name=payload.name,
            email=payload.email,
            company=payload.company,
            need=payload.need,
            budget=payload.budget,
        )
        ctx.session.add(lead)
        ctx.session.flush()
        return ExecutionResult(str(lead.id), {"lead_id": str(lead.id)})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Delete the lead."""
        lead = ctx.session.get(CRMLeadLocal, uuid.UUID(result.external_ref))
        if lead:
            ctx.session.delete(lead)
            ctx.session.flush()
