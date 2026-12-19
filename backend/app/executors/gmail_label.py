"""label_email: apply a MailPilot label to the source message."""

from __future__ import annotations

from app.executors.base import ExecutionContext, ExecutionResult, Executor, google_errors
from app.ingestion.gmail_client import GmailClient
from app.schemas.actions import LabelPayload


class GmailLabelExecutor(Executor[LabelPayload]):
    """Labeling twice is a no-op in Gmail, so this is naturally idempotent."""

    def __init__(self, client: GmailClient) -> None:
        self._client = client

    def execute(self, ctx: ExecutionContext, payload: LabelPayload) -> ExecutionResult:
        """Create the label if needed and apply it."""
        with google_errors("Gmail"):
            label_id = self._client.ensure_label(payload.label)
            self._client.add_label(ctx.gmail_message_id, label_id)
        return ExecutionResult(label_id, {"label": payload.label, "label_id": label_id})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Remove the label from the message (the label itself stays)."""
        with google_errors("Gmail"):
            self._client.remove_label(ctx.gmail_message_id, result.external_ref)
