"""HTTP API: authentication, CSRF, every route, and reviewer decisions end to end."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import OperationalError as DatabaseError
from sqlalchemy.orm import Session

from app.alerts import record_heartbeat
from app.api.deps import CeleryDispatcher, get_db, get_dispatcher
from app.config import Environment, get_settings
from app.db.enums import (
    ActionStatus,
    ActionType,
    ApprovalDecision,
    Category,
    EmailStatus,
    LLMPurpose,
    RiskTier,
)
from app.db.models import Approval, LLMCall, ProposedAction
from app.executors.service import execute_action
from app.main import create_app
from app.pipeline.analyze import ReviewerInput
from app.security import auth
from app.workers import tasks
from tests.factories import PAYLOADS, event_types, make_action, make_classification, make_email

SETTINGS = get_settings()
PASSWORD = "test-password"
PUBLIC = {("POST", "/auth/login"), ("GET", "/health"), ("GET", "/health/worker")}


@dataclass
class Queue:
    """Records what would have been queued."""

    emails: list[tuple[uuid.UUID, ReviewerInput]] = field(default_factory=list)
    actions: list[uuid.UUID] = field(default_factory=list)

    def process_email(self, email_id: uuid.UUID, reviewer: ReviewerInput) -> None:
        self.emails.append((email_id, reviewer))

    def execute_action(self, action_id: uuid.UUID) -> None:
        self.actions.append(action_id)


@pytest.fixture
def queue() -> Queue:
    return Queue()


@pytest.fixture
def app(db: Session, queue: Queue) -> FastAPI:
    application = create_app()
    application.dependency_overrides[get_db] = lambda: db
    application.dependency_overrides[get_dispatcher] = lambda: queue
    return application


@pytest.fixture
def anonymous(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(anonymous: TestClient) -> TestClient:
    """A signed-in client that sends the CSRF token."""
    response = anonymous.post("/auth/login", json={"username": "admin", "password": PASSWORD})
    anonymous.headers[auth.CSRF_HEADER] = response.json()["csrf_token"]
    return anonymous


def protected_routes() -> list[tuple[str, str]]:
    paths: dict[str, dict[str, Any]] = create_app().openapi()["paths"]
    routes = {(method.upper(), path) for path, methods in paths.items() for method in methods}
    assert routes >= PUBLIC
    return sorted(routes - PUBLIC)


class TestAuth:
    def test_there_are_routes_to_protect(self) -> None:
        assert len(protected_routes()) >= 15

    @pytest.mark.parametrize(("method", "path"), protected_routes())
    def test_every_route_needs_a_session(
        self, anonymous: TestClient, method: str, path: str
    ) -> None:
        url = path.format(action_id=uuid.uuid4(), email_id=uuid.uuid4())
        assert anonymous.request(method, url, json={"payload": {}}).status_code == 401

    @pytest.mark.parametrize(
        ("method", "path"), [route for route in protected_routes() if route[0] != "GET"]
    )
    def test_every_change_needs_a_csrf_token(
        self, client: TestClient, method: str, path: str
    ) -> None:
        url = path.format(action_id=uuid.uuid4(), email_id=uuid.uuid4())
        for token in ("", "wrong"):
            response = client.request(method, url, json={}, headers={auth.CSRF_HEADER: token})
            assert response.status_code == 403

    def test_login_cookie_and_me(self, anonymous: TestClient) -> None:
        body = {"username": "admin", "password": PASSWORD}
        response = anonymous.post("/auth/login", json=body)
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "samesite=strict" in cookie
        assert anonymous.get("/auth/me").json() == response.json()

    def test_cookie_is_secure_in_production(self, app: FastAPI, anonymous: TestClient) -> None:
        prod = SETTINGS.model_copy(update={"environment": Environment.PROD})
        app.dependency_overrides[get_settings] = lambda: prod
        body = {"username": "admin", "password": PASSWORD}
        assert "secure" in anonymous.post("/auth/login", json=body).headers["set-cookie"].lower()

    def test_logout(self, client: TestClient) -> None:
        assert client.post("/auth/logout").status_code == 204
        assert client.get("/auth/me").status_code == 401

    def test_login_needs_json(self, anonymous: TestClient) -> None:
        form = {"username": "admin", "password": PASSWORD}
        assert anonymous.post("/auth/login", data=form).status_code == 422

    def test_rate_limit(self, anonymous: TestClient) -> None:
        for username in ("admin", "other", "admin", "admin", "admin"):
            body = {"username": username, "password": "wrong"}
            assert anonymous.post("/auth/login", json=body).status_code == 401
        body = {"username": "admin", "password": PASSWORD}
        response = anonymous.post("/auth/login", json=body)
        assert response.status_code == 429
        assert response.headers["retry-after"] == "300"

    def test_tampered_expired_and_foreign_sessions(self) -> None:
        token, session = auth.create_session("admin", SETTINGS)
        assert auth.read_session(token, SETTINGS) == session
        assert auth.read_session(token[:-2] + "xx", SETTINGS) is None
        expired = SETTINGS.model_copy(update={"session_max_age_seconds": -1})
        assert auth.read_session(token, expired) is None
        renamed = SETTINGS.model_copy(update={"admin_username": "someone"})
        assert auth.read_session(token, renamed) is None

    def test_overlong_password_is_just_wrong(self) -> None:
        assert not auth.verify_login("admin", "x" * 500, SETTINGS)

    @pytest.mark.parametrize(
        "change",
        [
            {"session_secret": SecretStr("short")},
            {"admin_password_hash": SecretStr("")},
            {
                "session_secret": SecretStr("change-me-to-a-long-random-string"),
                "environment": "prod",
            },
            {"admin_password_hash": SecretStr(auth.DEV_PASSWORD_HASH), "environment": "prod"},
        ],
    )
    def test_unsafe_config_refuses_to_start(self, change: dict[str, Any]) -> None:
        with pytest.raises(auth.InsecureConfigError):
            create_app(SETTINGS.model_copy(update=change))


class TestApp:
    def test_docs_only_in_dev(self) -> None:
        prod = SETTINGS.model_copy(update={"environment": Environment.PROD})
        with TestClient(create_app(prod)) as client:
            assert client.get("/docs").status_code == 404
            assert client.get("/openapi.json").status_code == 404

    def test_health_and_headers(self, anonymous: TestClient) -> None:
        response = anonymous.get("/health")
        assert response.json() == {"status": "ok"}
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"

    def test_health_without_database(self, app: FastAPI, anonymous: TestClient) -> None:
        class Broken:
            def execute(self, _: Any) -> None:
                raise DatabaseError("SELECT 1", {}, Exception("down"))

        app.dependency_overrides[get_db] = Broken
        assert anonymous.get("/health").status_code == 503

    def test_worker_health_and_alerts(self, client: TestClient, db: Session) -> None:
        assert client.get("/health/worker").status_code == 503
        assert [alert["kind"] for alert in client.get("/alerts").json()] == ["worker_silent"]
        record_heartbeat(db)
        assert client.get("/health/worker").json() == {"status": "ok"}
        assert client.get("/alerts").json() == []

    def test_cors_only_for_listed_origins(self, anonymous: TestClient) -> None:
        good = anonymous.get("/health", headers={"Origin": "http://localhost:3000"})
        assert good.headers["access-control-allow-origin"] == "http://localhost:3000"
        bad = anonymous.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in bad.headers


class TestQueueAndActivity:
    def test_queue_by_status(self, client: TestClient, db: Session) -> None:
        pending = make_action(db, ActionType.CREATE_REPLY_DRAFT, ActionStatus.PENDING_APPROVAL)
        make_action(db, status=ActionStatus.BLOCKED)
        page = client.get("/queue").json()
        assert page["total"] == 1
        item = page["items"][0]
        assert item["action"]["id"] == str(pending.id)
        assert item["action"]["locked_fields"] == ["thread_id", "to"]
        assert item["email"]["category"] == "other"
        assert client.get("/queue", params={"status": "blocked"}).json()["total"] == 1
        assert client.get("/queue", params={"status": "executed"}).status_code == 422

    def test_activity_separates_automatic_actions(self, client: TestClient, db: Session) -> None:
        auto = make_action(db)
        execute_action(db, auto.id, SETTINGS)
        manual = make_action(db, status=ActionStatus.PENDING_APPROVAL)
        client.post(f"/actions/{manual.id}/approve")
        execute_action(db, manual.id, SETTINGS)
        query: dict[str, Any] = {"status": "executed", "automatic": True}
        page = client.get("/actions", params=query).json()
        assert [item["action"]["id"] for item in page["items"]] == [str(auto.id)]
        assert page["items"][0]["action"]["undo_until"]
        query = {"automatic": False, "action_type": "label_email"}
        page = client.get("/actions", params=query).json()
        assert [item["action"]["id"] for item in page["items"]] == [str(manual.id)]


class TestDecisions:
    def post(self, client: TestClient, action: ProposedAction, verb: str, **body: Any) -> Any:
        return client.post(f"/actions/{action.id}/{verb}", json=body)

    def approval(self, db: Session, action: ProposedAction) -> Approval:
        return db.scalars(select(Approval).filter_by(proposed_action_id=action.id)).one()

    def test_approve_then_execute(self, client: TestClient, db: Session, queue: Queue) -> None:
        action = make_action(db, ActionType.CREATE_REPLY_DRAFT, ActionStatus.PENDING_APPROVAL)
        assert self.post(client, action, "approve").json()["status"] == "approved"
        assert queue.actions == [action.id]
        execute_action(db, action.id, SETTINGS)
        assert event_types(db, action) == [
            "action.approved",
            "action.executing",
            "action.executed",
        ]
        record = self.approval(db, action)
        assert (record.decision, record.reviewer) == (ApprovalDecision.APPROVE, "admin")
        assert self.post(client, action, "approve").status_code == 409
        assert queue.actions == [action.id]

    def test_edit_keeps_both_payloads(self, client: TestClient, db: Session) -> None:
        action = make_action(db, ActionType.CREATE_REPLY_DRAFT, ActionStatus.PENDING_APPROVAL)
        original = dict(action.payload)
        response = self.post(client, action, "edit-approve", payload={"body": "Edited"})
        assert response.json()["payload"] == {**original, "body": "Edited"}
        record = self.approval(db, action)
        assert record.original_payload == original
        assert record.edited_payload == {**original, "body": "Edited"}
        assert event_types(db, action) == ["policy.decided", "action.edited", "action.approved"]

    @pytest.mark.parametrize(
        "edits", [{"to": "x@evil.example"}, {"bcc": "x@evil.example"}, {"subject": 5}]
    )
    def test_bad_edits(
        self, client: TestClient, db: Session, queue: Queue, edits: dict[str, Any]
    ) -> None:
        action = make_action(db, ActionType.CREATE_REPLY_DRAFT, ActionStatus.PENDING_APPROVAL)
        assert self.post(client, action, "edit-approve", payload=edits).status_code == 422
        assert action.status is ActionStatus.PENDING_APPROVAL
        assert queue.actions == []

    def test_edit_cannot_change_the_action_type(self, client: TestClient, db: Session) -> None:
        action = make_action(db, status=ActionStatus.PENDING_APPROVAL)
        response = client.post(
            f"/actions/{action.id}/edit-approve",
            json={"payload": {}, "action_type": "create_ticket"},
        )
        assert response.status_code == 422

    def test_edit_is_checked_by_policy_again(self, client: TestClient, db: Session) -> None:
        kind = ActionType.LOG_INVOICE_TO_SHEET
        action = make_action(db, kind, ActionStatus.PENDING_APPROVAL)
        body = self.post(client, action, "edit-approve", payload={"amount": "900000"}).json()
        assert body["risk_tier"] == RiskTier.HIGH
        assert "invoice.over_limit" in body["policy_rule_ids"]

    def test_edit_of_a_flagged_email_is_refused(self, client: TestClient, db: Session) -> None:
        email = make_email(db)
        action = make_action(db, ActionType.CREATE_TICKET, ActionStatus.PENDING_APPROVAL, email)
        action.classification_id = make_classification(db, email, injection_suspected=True).id
        db.flush()
        response = self.post(client, action, "edit-approve", payload={"title": "x"})
        assert response.status_code == 409

    def test_payload_is_in_reading_order(self, client: TestClient, db: Session) -> None:
        action = make_action(db, ActionType.CREATE_REPLY_DRAFT, ActionStatus.PENDING_APPROVAL)
        db.expire(action)
        item = client.get("/queue").json()["items"][0]
        assert list(item["action"]["payload"]) == ["to", "thread_id", "subject", "body"]

    def test_empty_draft_cannot_be_approved(self, client: TestClient, db: Session) -> None:
        payload = {**PAYLOADS[ActionType.CREATE_REPLY_DRAFT], "body": " "}
        kind = ActionType.CREATE_REPLY_DRAFT
        action = make_action(db, kind, ActionStatus.PENDING_APPROVAL, payload=payload)
        assert self.post(client, action, "approve").status_code == 409
        assert self.post(client, action, "edit-approve", payload={"body": "Hi"}).is_success

    def test_invalid_stored_payload_cannot_be_approved(
        self, client: TestClient, db: Session
    ) -> None:
        action = make_action(db, status=ActionStatus.PENDING_APPROVAL, payload={"oops": 1})
        assert self.post(client, action, "approve").status_code == 409

    def test_blocked_can_only_be_rejected(self, client: TestClient, db: Session) -> None:
        action = make_action(db, ActionType.CREATE_TICKET, ActionStatus.BLOCKED)
        for verb in ("approve", "retry", "undo"):
            assert self.post(client, action, verb).status_code == 409
        assert self.post(client, action, "edit-approve", payload={}).status_code == 409
        response = self.post(client, action, "reject", comment="phishing")
        assert response.json()["status"] == "rejected"
        assert self.approval(db, action).comment == "phishing"
        assert self.post(client, action, "reject").status_code == 409

    def test_retry(self, client: TestClient, db: Session, queue: Queue) -> None:
        action = make_action(db, status=ActionStatus.FAILED)
        assert self.post(client, action, "retry").json()["status"] == "approved"
        assert queue.actions == [action.id]

    def test_undo(self, client: TestClient, db: Session) -> None:
        action = make_action(db)
        execute_action(db, action.id, SETTINGS)
        body = self.post(client, action, "undo").json()
        assert (body["status"], body["undo_until"]) == ("undone", None)
        assert event_types(db, action)[-1] == "action.undone"
        assert self.post(client, action, "undo").status_code == 409

    def test_undo_failure_is_reported(
        self, app: FastAPI, client: TestClient, db: Session, tmp_path: Any
    ) -> None:
        action = make_action(db)
        execute_action(db, action.id, SETTINGS)
        live = {"executor_mode": "live", "google_token_path": tmp_path / "none"}
        app.dependency_overrides[get_settings] = lambda: SETTINGS.model_copy(update=live)
        assert self.post(client, action, "undo").status_code == 502
        assert action.status is ActionStatus.EXECUTED

    def test_unknown_action(self, client: TestClient) -> None:
        assert client.post(f"/actions/{uuid.uuid4()}/approve").status_code == 404


class TestEmails:
    def test_list_filters(self, client: TestClient, db: Session) -> None:
        now = datetime.now(UTC)
        old = make_email(db, subject="Old 100% offer", received_at=now - timedelta(days=1))
        new = make_email(db, subject="New", status=EmailStatus.FAILED, needs_review=True)
        make_classification(db, old, created_at=now - timedelta(hours=1))
        make_classification(db, old, category=Category.INVOICE, created_at=now)

        def ids(**params: Any) -> list[str]:
            page = client.get("/emails", params=params).json()
            assert page["total"] >= len(page["items"])
            return [item["id"] for item in page["items"]]

        assert ids() == [str(new.id), str(old.id)]
        assert ids(limit=1, offset=1) == [str(old.id)]
        assert ids(needs_review=True) == [str(new.id)]
        assert ids(status="failed") == [str(new.id)]
        assert ids(category="invoice") == [str(old.id)]
        assert ids(category="other") == []
        assert ids(q="100%") == [str(old.id)]
        assert ids(q="100_") == []

    def test_detail(self, client: TestClient, db: Session) -> None:
        action = make_action(db)
        execute_action(db, action.id, SETTINGS)
        body = client.get(f"/emails/{action.email_id}").json()
        assert body["body_text"] == "Hello there"
        assert body["classification"]["category"] == "other"
        assert [a["id"] for a in body["actions"]] == [str(action.id)]
        assert [e["status"] for e in body["executions"]] == ["success"]
        assert [e["event_type"] for e in body["audit"]] == ["action.executing", "action.executed"]

    def test_detail_before_processing_and_unknown(self, client: TestClient, db: Session) -> None:
        assert client.get(f"/emails/{make_email(db).id}").json()["classification"] is None
        assert client.get(f"/emails/{uuid.uuid4()}").status_code == 404

    def test_reprocess(self, client: TestClient, db: Session, queue: Queue) -> None:
        email = make_email(db, status=EmailStatus.PROCESSED)
        url = f"/emails/{email.id}/reprocess"
        response = client.post(url, json={"category": "invoice", "clear_injection": True})
        assert response.status_code == 202
        assert queue.emails == [(email.id, ReviewerInput(Category.INVOICE, True))]
        assert email.status is EmailStatus.NEW
        assert client.post(url, json={}).status_code == 409
        assert client.post(url, json={"category": "spam"}).status_code == 422

    def test_reprocess_after_purge(self, client: TestClient, db: Session) -> None:
        purged = {"status": EmailStatus.PROCESSED, "body_purged_at": datetime.now(UTC)}
        email = make_email(db, **purged)
        assert client.post(f"/emails/{email.id}/reprocess", json={}).status_code == 409

    def test_mark_reviewed(self, client: TestClient, db: Session) -> None:
        email = make_email(db, needs_review=True)
        assert client.post(f"/emails/{email.id}/reviewed").json()["needs_review"] is False
        assert client.post(f"/emails/{uuid.uuid4()}/reviewed").status_code == 404


def test_audit_filters_and_paging(client: TestClient, db: Session) -> None:
    action = make_action(db)
    execute_action(db, action.id, SETTINGS)

    def events(**params: Any) -> list[str]:
        items = client.get("/audit", params=params).json()["items"]
        return [item["event_type"] for item in items]

    assert events() == ["action.executed", "action.executing", "auth.login"]
    assert events(actor="user") == ["auth.login"]
    assert len(events(event_type="action.")) == 2
    assert len(events(email_id=str(action.email_id), action_id=str(action.id))) == 2
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert events(since=tomorrow) == []
    assert len(events(until=tomorrow)) == 3
    first = client.get("/audit", params={"limit": 2}).json()
    rest = client.get("/audit", params={"limit": 2, "before_id": first["next_before_id"]}).json()
    assert [item["event_type"] for item in rest["items"]] == ["auth.login"]
    assert rest["next_before_id"] is None


def test_metrics(client: TestClient, db: Session) -> None:
    empty = client.get("/metrics").json()
    assert empty["override_rate"] is None
    assert empty["cost_per_email_usd"] is None
    assert len(empty["daily"]) == 7

    auto = make_action(db)
    execute_action(db, auto.id, SETTINGS)
    make_action(db, status=ActionStatus.FAILED)
    for verb, body in (("approve", {}), ("edit-approve", {"payload": {}}), ("reject", {})):
        action = make_action(db, status=ActionStatus.PENDING_APPROVAL)
        client.post(f"/actions/{action.id}/{verb}", json=body)
    db.add(
        LLMCall(
            email_id=auto.email_id,
            purpose=LLMPurpose.CLASSIFY,
            provider="mock",
            model="m",
            prompt_version="v1",
            cost_usd="0.02",
            latency_ms=400,
            success=True,
        )
    )
    old = make_email(db)
    old.created_at = datetime.now(UTC) - timedelta(days=20)
    db.flush()
    result = client.get("/metrics").json()
    assert result["emails_total"] == 5
    assert result["emails_by_category"] == {"other": 5}
    assert result["auto_executed"] == 1
    assert [result[k] for k in ("approved", "edited", "rejected")] == [1, 1, 1]
    assert result["override_rate"] == pytest.approx(2 / 3)
    assert result["failure_rate"] == pytest.approx(1 / 2)
    assert result["avg_llm_latency_ms"] == 400
    assert result["cost_per_email_usd"] == pytest.approx(0.02)
    assert result["daily"][-1] == {
        "day": result["daily"][-1]["day"],
        "emails": {"other": 5},
        "cost_usd": 0.02,
    }
    assert client.get("/metrics", params={"days": 30}).json()["emails_total"] == 6
    assert client.get("/metrics", params={"days": 400}).status_code == 422


def test_policy_settings_expose_no_secrets(client: TestClient) -> None:
    response = client.get("/settings/policy")
    body = response.json()
    assert body["base_tiers"]["create_reply_draft"] == "medium"
    assert body["executor_mode"] == "mock"
    assert SETTINGS.session_secret.get_secret_value() not in response.text
    assert SETTINGS.admin_password_hash.get_secret_value() not in response.text


class TestCeleryDispatcher:
    def test_queues_tasks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sent: list[tuple[Any, ...]] = []
        monkeypatch.setattr(tasks.process_email_task, "delay", lambda *a: sent.append(a))
        monkeypatch.setattr(tasks.execute_action_task, "delay", lambda *a: sent.append(a))
        one, two = uuid.uuid4(), uuid.uuid4()
        dispatcher = CeleryDispatcher()
        dispatcher.process_email(one, ReviewerInput(Category.INVOICE, True))
        dispatcher.process_email(one, ReviewerInput())
        dispatcher.execute_action(two)
        assert sent == [(str(one), "invoice", True), (str(one), None, False), (str(two),)]

    def test_survives_a_missing_broker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def down(*_: Any) -> None:
            raise OperationalError

        monkeypatch.setattr(tasks.process_email_task, "delay", down)
        monkeypatch.setattr(tasks.execute_action_task, "delay", down)
        dispatcher = CeleryDispatcher()
        dispatcher.process_email(uuid.uuid4(), ReviewerInput())
        dispatcher.execute_action(uuid.uuid4())
