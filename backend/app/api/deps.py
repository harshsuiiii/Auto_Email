"""Shared FastAPI dependencies: database session, settings, login and CSRF, task queue."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request, status
from kombu.exceptions import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.session import get_sessionmaker
from app.pipeline.analyze import ReviewerInput
from app.security.auth import (
    CSRF_HEADER,
    SESSION_COOKIE,
    UserSession,
    csrf_matches,
    read_session,
)

logger = logging.getLogger(__name__)

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_db() -> Iterator[Session]:
    """One session per request. Services commit; anything left over is rolled back."""
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]


def require_user(request: Request, settings: SettingsDep) -> UserSession:
    """Require a valid session cookie, and a matching CSRF header on anything but reads."""
    session = read_session(request.cookies.get(SESSION_COOKIE, ""), settings)
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in first")
    if request.method not in _SAFE_METHODS and not csrf_matches(
        session, request.headers.get(CSRF_HEADER)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or wrong CSRF token")
    return session


UserDep = Annotated[UserSession, Depends(require_user)]


class Dispatcher(Protocol):
    """Hands work to the background workers."""

    def process_email(self, email_id: uuid.UUID, reviewer: ReviewerInput) -> None:
        """Queue an email for processing."""

    def execute_action(self, action_id: uuid.UUID) -> None:
        """Queue an approved action."""


class CeleryDispatcher:
    """Queues Celery tasks. If Redis is down, the sweep task picks the work up later."""

    def process_email(self, email_id: uuid.UUID, reviewer: ReviewerInput) -> None:
        """Queue an email for processing."""
        from app.workers.tasks import process_email_task

        category = reviewer.category.value if reviewer.category else None
        try:
            process_email_task.delay(str(email_id), category, reviewer.clear_injection)
        except OperationalError:
            logger.warning("queue unavailable; email %s waits for the sweep", email_id)

    def execute_action(self, action_id: uuid.UUID) -> None:
        """Queue an approved action."""
        from app.workers.tasks import execute_action_task

        try:
            execute_action_task.delay(str(action_id))
        except OperationalError:
            logger.warning("queue unavailable; action %s waits for the sweep", action_id)


def get_dispatcher() -> Dispatcher:
    """The production dispatcher; tests override this."""
    return CeleryDispatcher()


DispatcherDep = Annotated[Dispatcher, Depends(get_dispatcher)]
