"""create_calendar_hold: a tentative event with no guests, so no invitation is sent."""

from __future__ import annotations

from typing import Any

from googleapiclient.errors import HttpError

from app.executors.base import ExecutionContext, ExecutionResult, Executor, google_errors
from app.schemas.actions import CalendarHoldPayload


class CalendarExecutor(Executor[CalendarHoldPayload]):
    """The event id is derived from the idempotency key, so Google rejects duplicates."""

    def __init__(self, service: Any) -> None:
        self._events = service.events()

    def execute(self, ctx: ExecutionContext, payload: CalendarHoldPayload) -> ExecutionResult:
        """Insert the hold; a 409 means an earlier attempt already created it."""
        event_id = ctx.idempotency_key  # hex is valid base32hex, as event ids require
        notes = ["Tentative hold created by MailPilot. No invitations were sent."]
        if payload.attendees_note:
            notes.append("Mentioned in the email: " + ", ".join(payload.attendees_note))
        body = {
            "id": event_id,
            "summary": payload.title,
            "description": "\n".join(notes),
            "start": {"dateTime": payload.start.isoformat()},
            "end": {"dateTime": payload.end.isoformat()},
            "status": "tentative",
        }
        reused = False
        with google_errors("Calendar"):
            try:
                self._events.insert(
                    calendarId=payload.calendar_id, body=body, sendUpdates="none"
                ).execute()
            except HttpError as exc:
                if exc.resp.status != 409:
                    raise
                reused = True
        return ExecutionResult(event_id, {"calendar_id": payload.calendar_id, "reused": reused})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Delete the hold; already deleted is fine."""
        with google_errors("Calendar"):
            try:
                self._events.delete(
                    calendarId=result.response["calendar_id"],
                    eventId=result.external_ref,
                    sendUpdates="none",
                ).execute()
            except HttpError as exc:
                if exc.resp.status not in (404, 410):
                    raise
