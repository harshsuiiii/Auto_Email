"""Poll Gmail for new messages using the history API."""

from __future__ import annotations

import logging
import uuid

from googleapiclient.errors import HttpError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import SyncState
from app.ingestion.dedupe import is_known, store_email
from app.ingestion.gmail_client import GmailClient, HistoryExpiredError
from app.ingestion.message import parse_message

logger = logging.getLogger(__name__)


class LabelNotFoundError(Exception):
    """GMAIL_WATCH_LABEL does not exist in the mailbox."""


def poll_inbox(session: Session, client: GmailClient, settings: Settings) -> list[uuid.UUID]:
    """Store messages that arrived since the last poll. Returns the new email ids.

    The cursor only moves after every message is stored, so an error part-way means
    the same range is read again next time; already stored messages are skipped.
    """
    label_id = client.resolve_label_id(settings.gmail_watch_label)
    if label_id is None:
        raise LabelNotFoundError(f"there is no label {settings.gmail_watch_label!r}")
    key = f"gmail_history_id:{label_id}"
    state = session.get(SyncState, key)
    message_ids: list[str] = []
    cursor: str | None = None
    if state:
        try:
            message_ids, cursor = client.list_added_since(state.value, label_id)
        except HistoryExpiredError:
            logger.warning("Gmail history expired; listing recent unread messages instead")
    if cursor is None:
        # Read the cursor first, so mail arriving during the listing is not missed.
        cursor = client.current_history_id()
        message_ids = client.list_recent_unread(label_id, settings.gmail_initial_fetch_limit)

    stored: list[uuid.UUID] = []
    for message_id in message_ids:
        email_id = _ingest(session, client, message_id, settings)
        if email_id:
            stored.append(email_id)
    if state:
        state.value = cursor
    else:
        session.add(SyncState(key=key, value=cursor))
    session.commit()
    return stored


def _ingest(
    session: Session, client: GmailClient, message_id: str, settings: Settings
) -> uuid.UUID | None:
    """Fetch, parse and store one message in its own transaction."""
    if is_known(session, message_id):
        return None
    try:
        message = client.get_message(message_id)
        raw = parse_message(
            message,
            lambda attachment_id: client.get_attachment(message_id, attachment_id),
            int(settings.max_attachment_mb * 1024 * 1024),
        )
    except HttpError as exc:
        if exc.resp.status == 404:
            return None  # deleted or moved since it was listed
        raise
    if "DRAFT" in message.get("labelIds", []):
        return None
    email = store_email(session, raw, settings)
    session.commit()
    return email.id if email else None
