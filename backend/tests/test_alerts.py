"""Alerts: what is reported, when it is sent, and that nothing private leaks."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from googleapiclient.errors import HttpError
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import alerts
from app.alerts import AlertKind, current_alerts, send_new_alerts
from app.config import get_settings
from app.db.enums import ActionStatus, EmailStatus
from app.db.models import AuditEvent, SyncState
from app.ingestion.google_auth import GoogleAuthError
from app.workers import tasks
from tests.factories import make_action, make_email
from tests.stubs import http_error

URL = "https://hooks.example/services/secret-part"
SETTINGS = get_settings().model_copy(update={"alert_webhook_url": SecretStr(URL)})


@pytest.fixture(autouse=True)
def alive(db: Session) -> None:
    alerts.record_heartbeat(db)


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A fake webhook: `texts` holds delivered messages, `status` is what it answers."""
    state: dict[str, Any] = {"texts": [], "status": 200}

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == URL
        if state["status"] == 200:
            state["texts"].append(json.loads(request.content)["text"])
        return httpx.Response(state["status"])

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(alerts.httpx, "post", client.post)
    return state


def kinds(db: Session) -> list[AlertKind]:
    return [alert.kind for alert in current_alerts(db, SETTINGS)]


def age_state(db: Session, key: str, change: Callable[[str], str]) -> None:
    value = db.scalar(select(SyncState.value).where(SyncState.key == key))
    assert value
    db.execute(update(SyncState).where(SyncState.key == key).values(value=change(value)))


def test_all_well(db: Session, hook: dict[str, Any]) -> None:
    assert kinds(db) == []
    assert send_new_alerts(db, SETTINGS) == 0


def test_silent_worker(db: Session, hook: dict[str, Any]) -> None:
    old = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
    age_state(db, "worker_heartbeat", lambda _: old)
    assert kinds(db) == [AlertKind.WORKER_SILENT]
    assert send_new_alerts(db, SETTINGS) == 0


def test_failures_are_counted_until_someone_deals_with_them(db: Session) -> None:
    action = make_action(db, status=ActionStatus.FAILED)
    email = make_email(db, status=EmailStatus.FAILED, needs_review=True)
    assert kinds(db) == [AlertKind.ACTIONS_FAILED, AlertKind.EMAILS_FAILED]
    action.status, email.needs_review = ActionStatus.REJECTED, False
    db.flush()
    assert kinds(db) == []


def test_temporary_poll_failure_is_reported_only_when_it_lasts(db: Session) -> None:
    alerts.record_poll_failure(db, "HttpError 503", needs_action=False)
    assert kinds(db) == []

    def earlier(value: str) -> str:
        old = datetime.now(UTC) - timedelta(minutes=11)
        return json.dumps({**json.loads(value), "since": old.isoformat()})

    age_state(db, "gmail_poll_failure", earlier)
    alerts.record_poll_failure(db, "TimeoutError", needs_action=False)
    [alert] = current_alerts(db, SETTINGS)
    assert alert.kind is AlertKind.GMAIL_FAILING
    assert "TimeoutError" in alert.message
    alerts.record_poll_success(db)
    assert kinds(db) == []


def test_long_errors_fit_in_the_table(db: Session) -> None:
    alerts.record_poll_failure(db, 'é"' * 300, needs_action=True)
    assert kinds(db) == [AlertKind.GMAIL_FAILING]


class TestDelivery:
    def test_sent_once_then_again_after_the_cooldown(
        self, db: Session, hook: dict[str, Any]
    ) -> None:
        email = make_email(db, subject="Private subject")
        make_action(db, status=ActionStatus.FAILED, email=email)
        assert [send_new_alerts(db, SETTINGS), send_new_alerts(db, SETTINGS)] == [1, 0]
        assert hook["texts"] == ["MailPilot: 1 action failed. Retry or reject from the queue."]
        newer = make_action(db, status=ActionStatus.FAILED)
        newer.updated_at = datetime.now(UTC) + timedelta(seconds=5)
        db.flush()
        assert send_new_alerts(db, SETTINGS) == 0

        def an_hour_ago(value: str) -> str:
            sent = datetime.now(UTC) - timedelta(minutes=61)
            return json.dumps({**json.loads(value), "sent": sent.isoformat()})

        age_state(db, "alert_sent:actions_failed", an_hour_ago)
        assert send_new_alerts(db, SETTINGS) == 1
        assert "2 actions failed" in hook["texts"][-1]
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "alert.sent")).all()
        assert [event.details for event in events] == [{"kind": "actions_failed"}] * 2

    def test_failed_delivery_is_retried_and_hides_the_url(
        self, db: Session, hook: dict[str, Any], caplog: pytest.LogCaptureFixture
    ) -> None:
        make_action(db, status=ActionStatus.FAILED)
        hook["status"] = 500
        with caplog.at_level(logging.INFO):
            assert send_new_alerts(db, SETTINGS) == 0
            hook["status"] = 200
            assert send_new_alerts(db, SETTINGS) == 1
        assert "could not deliver" in caplog.text
        assert "secret-part" not in caplog.text

    def test_without_a_webhook_nothing_is_sent(self, db: Session, hook: dict[str, Any]) -> None:
        make_action(db, status=ActionStatus.FAILED)
        assert send_new_alerts(db, get_settings()) == 0
        assert hook["texts"] == []


class TestTasks:
    @pytest.fixture(autouse=True)
    def connected(self, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        @contextmanager
        def scope() -> Iterator[Session]:
            yield db
            db.commit()

        monkeypatch.setattr(tasks, "session_scope", scope)
        monkeypatch.setattr(tasks, "get_settings", lambda: SETTINGS)
        monkeypatch.setattr(tasks, "is_connected", lambda _: True)
        monkeypatch.setattr(tasks, "GmailClient", lambda _: None)
        monkeypatch.setattr(tasks, "build_service", lambda *_: None)

    def poll(self, monkeypatch: pytest.MonkeyPatch, error: Exception | None) -> None:
        def run(*_: Any) -> list[Any]:
            if error:
                raise error
            return []

        monkeypatch.setattr(tasks, "poll_inbox", run)
        tasks.poll_inbox_task()

    def test_poll_outcome_is_recorded(self, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        self.poll(monkeypatch, GoogleAuthError("Google token was revoked"))
        [alert] = current_alerts(db, SETTINGS)
        assert "revoked" in alert.message
        self.poll(monkeypatch, None)
        assert kinds(db) == []

    @pytest.mark.parametrize("error", [http_error(503), RuntimeError("quotes the email")])
    def test_other_errors_record_only_their_type(
        self, db: Session, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        self.poll(monkeypatch, error)
        value = db.scalar(select(SyncState.value).where(SyncState.key == "gmail_poll_failure"))
        name = "HttpError 503" if isinstance(error, HttpError) else "RuntimeError"
        assert json.loads(value or "")["error"] == name

    def test_sweep_sends_alerts(self, db: Session, hook: dict[str, Any]) -> None:
        make_action(db, status=ActionStatus.FAILED)
        tasks.sweep_task()
        assert len(hook["texts"]) == 1
