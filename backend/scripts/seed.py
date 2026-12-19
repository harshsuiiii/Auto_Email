"""Put sample emails through the real ingestion, pipeline and executors.

Uses whatever LLM_PROVIDER and EXECUTOR_MODE are configured; both default to mock.

Usage: python -m scripts.seed [--if-empty]
"""

from __future__ import annotations

import argparse
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.config import get_settings
from app.db.models import Email
from app.db.session import session_scope
from app.executors.service import execute_action
from app.ingestion.dedupe import store_email
from app.llm.factory import get_provider
from app.parsing.prepare import RawAttachment, RawEmail
from app.pipeline.process import process_email
from scripts.seed_data import SEED_EMAILS

logger = logging.getLogger("seed")


def to_raw_email(data: dict[str, Any], received_at: datetime) -> RawEmail:
    """Build a `RawEmail` from one seed entry."""
    return RawEmail(
        gmail_message_id=data["gmail_message_id"],
        thread_id=data.get("thread_id"),
        rfc_message_id=f"<{data['gmail_message_id']}@seed.invalid>",
        from_address=data["from_address"],
        from_name=data.get("from_name"),
        sender_verified=data.get("sender_verified", False),
        to_addresses=tuple(data.get("to_addresses", ())),
        subject=data.get("subject", ""),
        received_at=received_at,
        body_text=data.get("body_text", ""),
        body_html=data.get("body_html", ""),
        attachments=tuple(
            RawAttachment(a["filename"], a["mime_type"], a["size_bytes"], text=a["text"])
            for a in data.get("attachments", ())
        ),
    )


def main() -> None:
    """Seed sample emails (skipping any already present)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--if-empty", action="store_true", help="only seed an empty database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("app").setLevel(logging.WARNING)
    settings = get_settings()

    with session_scope() as session:
        if args.if_empty and session.scalar(select(func.count(Email.id))):
            logger.info("Database already has emails; skipping seed.")
            return
        now = datetime.now(UTC)
        seeded = 0
        for offset, data in enumerate(SEED_EMAILS):
            raw = to_raw_email(data, now - timedelta(minutes=10 * offset))
            email = store_email(session, raw, settings)
            session.commit()
            if email is None:
                continue
            for action_id in process_email(
                session, email.id, settings, lambda: get_provider(settings)
            ):
                execute_action(session, action_id, settings)
            seeded += 1
            logger.info("  %-20s %s", data["gmail_message_id"], email.status.value)
        logger.info("Seeded %d emails.", seeded)


if __name__ == "__main__":
    main()
