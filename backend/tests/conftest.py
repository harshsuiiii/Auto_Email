"""Shared fixtures. Tests run against a real Postgres database (`mailpilot_test`)."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator

# Test configuration must be in place before any `app` module reads settings.
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://mailpilot:mailpilot@localhost:5432/mailpilot_test",
)
os.environ.update(
    {
        "DATABASE_URL": TEST_DATABASE_URL,
        "ENVIRONMENT": "dev",
        "LLM_PROVIDER": "mock",
        # Never let a developer's real key or model choice leak into tests.
        "GROQ_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "LLM_CLASSIFY_MODEL": "",
        "LLM_DRAFT_MODEL": "",
        "EXECUTOR_MODE": "mock",
        "CRM_BACKEND": "local",
        "AUTO_EXECUTE_ENABLED": "true",
        "EXECUTOR_BACKOFF_SECONDS": "0",
        "ADMIN_USERNAME": "admin",
        # bcrypt hash of "test-password"
        "ADMIN_PASSWORD_HASH": "$2b$04$l3XYin/NQs60vZ57AdPgVuBsRDPPY7Nn0XMtG2MwcuRGpv32mpzae",
        "SESSION_SECRET": "test-session-secret-that-is-long-enough-1234567890",
        "INVOICE_SHEET_ID": "test-sheet-id",
        "CALENDAR_ID": "test-calendar",
        "LANGFUSE_ENABLED": "false",
    }
)

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.config import BACKEND_DIR, get_settings

# Importing the PDF libraries under the coverage tracer takes minutes instead of seconds.
# They are not measured anyway, so load them with tracing paused.
_tracer = sys.gettrace()
sys.settrace(None)
import pdfplumber  # noqa: F401
import pypdf  # noqa: F401

sys.settrace(_tracer)


def _ensure_database(url: str) -> None:
    target = make_url(url)
    admin = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": target.database}
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """Fresh schema built by the real Alembic migrations (so the trigger is tested too)."""
    get_settings.cache_clear()
    _ensure_database(TEST_DATABASE_URL)
    eng = create_engine(TEST_DATABASE_URL, future=True)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after each test (commits become savepoints)."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
