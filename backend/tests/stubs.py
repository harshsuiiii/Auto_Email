"""Fakes for the LLM and Gmail used by pipeline, worker and API tests."""

from __future__ import annotations

import base64
import json
from typing import Any

from googleapiclient.errors import HttpError
from httplib2 import Response

from app.config import LLMProviderName
from app.db.enums import LLMPurpose
from app.ingestion.gmail_client import HistoryExpiredError
from app.llm.provider import LLMProvider, LLMRequest, LLMResponse


def wire_json(category: str, confidence: float = 0.95, **kwargs: Any) -> str:
    """Model output in the wire format. `fields` maps a name to (value, confidence, evidence)."""
    fields = [
        {
            "name": name,
            "value": None if isinstance(value, list) else value,
            "items": value if isinstance(value, list) else [],
            "confidence": score,
            "evidence": [evidence],
        }
        for name, (value, score, evidence) in kwargs.get("fields", {}).items()
    ]
    return json.dumps(
        {
            "category": category,
            "confidence": confidence,
            "summary": "A summary",
            "injection_suspected": kwargs.get("injection", False),
            "injection_reasons": kwargs.get("reasons", []),
            "fields": fields,
        }
    )


class StubProvider(LLMProvider):
    """Returns queued classify outputs (or raises them) and a fixed draft."""

    name = LLMProviderName.MOCK

    def __init__(self, *outputs: str | Exception, draft: str = "Thanks, we will reply.") -> None:
        self.outputs = list(outputs)
        self.draft = draft
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if request.purpose is LLMPurpose.DRAFT:
            text: str | Exception = self.draft
        else:
            text = self.outputs.pop(0)
        if isinstance(text, Exception):
            raise text
        return LLMResponse(text=text, model="stub", input_tokens=10, output_tokens=5, latency_ms=3)


def b64(text: str | bytes) -> str:
    """Gmail-style unpadded URL-safe base64."""
    raw = text.encode() if isinstance(text, str) else text
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def gmail_message(message_id: str, **kwargs: Any) -> dict[str, Any]:
    """A minimal Gmail message resource."""
    headers = kwargs.get("headers") or {
        "From": "Asha Rao <asha@client.example>",
        "Subject": "Hello",
        "Message-ID": f"<{message_id}@client.example>",
    }
    parts = kwargs.get("parts") or [
        {"mimeType": "text/plain", "body": {"data": b64(kwargs.get("text", "Hi there"))}}
    ]
    return {
        "id": message_id,
        "threadId": "thread-1",
        "labelIds": kwargs.get("labels", ["INBOX"]),
        "internalDate": "1733800000000",
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [{"name": k, "value": v} for k, v in headers.items()],
            "parts": parts,
        },
    }


class FakeGmail:
    """In-memory stand-in for the reading half of `GmailClient`."""

    def __init__(self, *messages: dict[str, Any], history_id: str = "100") -> None:
        self.messages = {message["id"]: message for message in messages}
        self.history_id = history_id
        self.expired = False
        self.fail_on: set[str] = set()
        self.fetched: list[str] = []

    def resolve_label_id(self, name: str) -> str | None:
        return name if name == "INBOX" else None

    def current_history_id(self) -> str:
        return self.history_id

    def list_recent_unread(self, label_id: str, limit: int) -> list[str]:
        return list(self.messages)[:limit]

    def list_added_since(self, history_id: str, label_id: str) -> tuple[list[str], str]:
        if self.expired:
            raise HistoryExpiredError(history_id)
        return list(self.messages), self.history_id

    def get_message(self, message_id: str) -> dict[str, Any]:
        self.fetched.append(message_id)
        if message_id in self.fail_on:
            raise http_error(500)
        if message_id not in self.messages:
            raise http_error(404)
        return self.messages[message_id]

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        return b"attachment"


def http_error(status: int) -> HttpError:
    """A Google client error with the given status."""
    return HttpError(Response({"status": str(status)}), b"{}")
