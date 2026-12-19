"""create_reply_draft: save a Gmail draft. Nothing here can send it."""

from __future__ import annotations

from googleapiclient.errors import HttpError

from app.executors.base import ExecutionContext, ExecutionResult, Executor, google_errors
from app.ingestion.gmail_client import GmailClient
from app.schemas.actions import ReplyDraftPayload


class GmailDraftExecutor(Executor[ReplyDraftPayload]):
    """Uses a Message-ID derived from the idempotency key to find an earlier attempt."""

    def __init__(self, client: GmailClient) -> None:
        self._client = client

    def execute(self, ctx: ExecutionContext, payload: ReplyDraftPayload) -> ExecutionResult:
        """Save the draft unless an earlier attempt already did."""
        message_id = f"<{ctx.idempotency_key}@mailpilot.invalid>"
        with google_errors("Gmail"):
            existing = self._client.find_draft(message_id)
            draft_id = existing or self._client.create_draft(
                to=payload.to,
                subject=payload.subject,
                body=payload.body,
                message_id=message_id,
                thread_id=payload.thread_id,
                in_reply_to=ctx.rfc_message_id,
            )
        return ExecutionResult(draft_id, {"draft_id": draft_id, "reused": bool(existing)})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Remove the draft; already gone (for example sent by the user) is fine."""
        with google_errors("Gmail"):
            try:
                self._client.discard_draft(result.external_ref)
            except HttpError as exc:
                if exc.resp.status != 404:
                    raise
