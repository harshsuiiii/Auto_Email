"""Celery tasks: thin wrappers that open a session and call the pipeline."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from googleapiclient.errors import HttpError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import (
    record_heartbeat,
    record_poll_failure,
    record_poll_success,
    send_new_alerts,
)
from app.config import Settings, get_settings
from app.db.enums import Category, EmailStatus
from app.db.models import Email, ProposedAction
from app.db.session import session_scope
from app.executors.service import RUNNABLE, execute_action, recover_stuck_actions
from app.ingestion.gmail_client import GmailClient
from app.ingestion.google_auth import GoogleAuthError, build_service, is_connected
from app.ingestion.poller import LabelNotFoundError, poll_inbox
from app.llm.factory import get_provider
from app.pipeline.analyze import ReviewerInput
from app.pipeline.process import process_email, recover_stuck_emails
from app.pipeline.retention import purge_old_bodies
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

SWEEP_BATCH = 100


@celery_app.task(name="mailpilot.poll_inbox")  # type: ignore[untyped-decorator]
def poll_inbox_task() -> None:
    """Fetch new Gmail messages and queue them for processing."""
    settings = get_settings()
    if not is_connected(settings):
        logger.debug("Gmail is not connected; skipping poll")
        with session_scope() as session:
            record_poll_success(session)
        return
    try:
        client = GmailClient(build_service(settings, "gmail", "v1"))
        with session_scope() as session:
            email_ids = poll_inbox(session, client, settings)
            record_poll_success(session)
    except (GoogleAuthError, LabelNotFoundError) as exc:
        logger.error("Gmail poll failed: %s", exc)
        _poll_failed(str(exc), needs_action=True)
        return
    except Exception as exc:  # whatever it is, polling has stopped and someone must hear of it
        logger.warning("Gmail poll failed, will try again: %s", type(exc).__name__)
        status = f" {exc.resp.status}" if isinstance(exc, HttpError) else ""
        _poll_failed(f"{type(exc).__name__}{status}", needs_action=False)
        return
    for email_id in email_ids:
        process_email_task.delay(str(email_id))


def _poll_failed(error: str, *, needs_action: bool) -> None:
    with session_scope() as session:
        record_poll_failure(session, error, needs_action=needs_action)


@celery_app.task(name="mailpilot.process_email")  # type: ignore[untyped-decorator]
def process_email_task(
    email_id: str, category: str | None = None, clear_injection: bool = False
) -> None:
    """Classify one email, store its proposals, and queue the automatic ones."""
    settings = get_settings()
    reviewer = ReviewerInput(Category(category) if category else None, clear_injection)
    with session_scope() as session:
        ready = process_email(
            session, uuid.UUID(email_id), settings, lambda: get_provider(settings), reviewer
        )
    for action_id in ready:
        execute_action_task.delay(str(action_id))


@celery_app.task(name="mailpilot.execute_action")  # type: ignore[untyped-decorator]
def execute_action_task(action_id: str) -> None:
    """Run one approved action."""
    with session_scope() as session:
        execute_action(session, uuid.UUID(action_id), get_settings())


@celery_app.task(name="mailpilot.sweep")  # type: ignore[untyped-decorator]
def sweep_task() -> None:
    """Re-queue lost work, fail work whose worker died, and report problems."""
    settings = get_settings()
    with session_scope() as session:
        record_heartbeat(session)
        stuck_after = timedelta(minutes=settings.stuck_after_minutes)
        recover_stuck_emails(session, stuck_after)
        recover_stuck_actions(session, stuck_after)
        email_ids, action_ids = find_undispatched(session, settings)
    for email_id in email_ids:
        process_email_task.delay(str(email_id))
    for action_id in action_ids:
        execute_action_task.delay(str(action_id))
    with session_scope() as session:
        send_new_alerts(session, settings)


@celery_app.task(name="mailpilot.purge_old_bodies")  # type: ignore[untyped-decorator]
def purge_old_bodies_task() -> None:
    """Apply the retention period."""
    with session_scope() as session:
        count = purge_old_bodies(session, get_settings())
    logger.info("purged the content of %d emails", count)


def find_undispatched(
    session: Session, settings: Settings
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """New emails and runnable actions that have waited longer than a healthy queue would take."""
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.redispatch_after_minutes)
    emails = session.scalars(
        select(Email.id)
        .where(Email.status == EmailStatus.NEW, Email.updated_at < cutoff)
        .order_by(Email.created_at)
        .limit(SWEEP_BATCH)
    )
    actions = session.scalars(
        select(ProposedAction.id)
        .where(ProposedAction.status.in_(RUNNABLE), ProposedAction.updated_at < cutoff)
        .order_by(ProposedAction.created_at)
        .limit(SWEEP_BATCH)
    )
    return list(emails), list(actions)
