"""Executor interface shared by live and mock implementations."""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from googleapiclient.errors import HttpError
from sqlalchemy.orm import Session

from app.ingestion.google_auth import GoogleAuthError
from app.schemas.actions import ActionPayload


class ExecutorError(Exception):
    """An action failed. `retryable` is False when trying again cannot help."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class ExecutionContext:
    """Facts about the source email, taken from the database rather than its content."""

    session: Session
    email_id: uuid.UUID
    gmail_message_id: str
    rfc_message_id: str | None
    idempotency_key: str


@dataclass(frozen=True)
class ExecutionResult:
    """What an executor created. `response` must hold everything `undo` needs."""

    external_ref: str
    response: dict[str, Any] = field(default_factory=dict)


class Executor[P: ActionPayload](ABC):
    """One action type. Implementations must be safe to call twice with the same key."""

    @abstractmethod
    def execute(self, ctx: ExecutionContext, payload: P) -> ExecutionResult:
        """Perform the action. Raises `ExecutorError` on failure."""

    @abstractmethod
    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Reverse a previous `execute`. Succeeds if it is already reversed."""


_RETRYABLE_STATUS = {408, 429}


def is_retryable_status(status: int) -> bool:
    """Rate limits, timeouts and server errors are worth retrying."""
    return status in _RETRYABLE_STATUS or status >= 500


@contextmanager
def google_errors(service: str) -> Iterator[None]:
    """Translate Google client errors into `ExecutorError`."""
    try:
        yield
    except HttpError as exc:
        status = int(exc.resp.status)
        rate_limited = status == 403 and "rateLimitExceeded" in str(exc.content)
        raise ExecutorError(
            f"{service} API error {status}", retryable=rate_limited or is_retryable_status(status)
        ) from exc
    except GoogleAuthError as exc:
        raise ExecutorError(str(exc), retryable=False) from exc
    except OSError as exc:
        raise ExecutorError(f"could not reach {service}") from exc
