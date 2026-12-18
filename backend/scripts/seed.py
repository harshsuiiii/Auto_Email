"""Insert sample emails as if they had been ingested from Gmail.

Usage: python -m scripts.seed [--if-empty]
"""

from __future__ import annotations

import argparse
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.db.models import Email
from app.db.session import session_scope
from scripts.seed_data import SEED_EMAILS

logger = logging.getLogger("seed")


def main() -> None:
    """Seed sample emails (skipping any already present)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--if-empty", action="store_true", help="only seed an empty database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    with session_scope() as session:
        if args.if_empty and session.scalar(select(func.count(Email.id))):
            logger.info("Database already has emails; skipping seed.")
            return
        now = datetime.now(UTC)
        inserted = 0
        for offset, raw in enumerate(SEED_EMAILS):
            exists = session.scalar(
                select(Email.id).where(Email.gmail_message_id == raw["gmail_message_id"])
            )
            if exists:
                continue
            body = raw.get("body_text") or raw.get("body_html") or ""
            session.add(
                Email(
                    gmail_message_id=raw["gmail_message_id"],
                    thread_id=raw.get("thread_id"),
                    from_address=raw["from_address"],
                    from_name=raw.get("from_name"),
                    to_addresses=raw.get("to_addresses", []),
                    subject=raw.get("subject", ""),
                    received_at=now - timedelta(minutes=10 * offset),
                    body_text=body,
                    body_latest=body,
                )
            )
            inserted += 1
        logger.info("Seeded %d emails.", inserted)


if __name__ == "__main__":
    main()
