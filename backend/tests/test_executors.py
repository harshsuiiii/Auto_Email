"""Execution service (exactly-once, retry, undo) and the live adapters against fake HTTP."""

from __future__ import annotations

import base64
import email
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httplib2
import httpx
import pytest
from googleapiclient.discovery import build
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import CRMBackend, ExecutorMode, Settings, get_settings
from app.db.enums import ActionStatus, ActionType, ExecutionOperation, ExecutionStatus, TicketStatus
from app.db.models import ActionExecution, CRMLeadLocal, ProposedAction, Ticket
from app.executors.base import ExecutionContext, ExecutionResult, Executor, ExecutorError
from app.executors.calendar import CalendarExecutor
from app.executors.crm_hubspot import HUBSPOT_BASE_URL, HubSpotExecutor, build_hubspot_client
from app.executors.gmail_draft import GmailDraftExecutor
from app.executors.gmail_label import GmailLabelExecutor
from app.executors.registry import get_executor
from app.executors.service import (
    ActionStateError,
    execute_action,
    recover_stuck_actions,
    undo_action,
    undo_deadline,
)
from app.executors.sheets import SheetsExecutor
from app.ingestion.gmail_client import GmailClient
from app.schemas.actions import validate_payload
from tests.factories import PAYLOADS, event_types, make_action

SETTINGS = get_settings()


class FlakyExecutor(Executor[Any]):
    """Raises the queued errors first, then succeeds."""

    def __init__(self, *errors: Exception, undo_error: Exception | None = None) -> None:
        self.errors = list(errors)
        self.undo_error = undo_error
        self.calls = 0

    def execute(self, ctx: ExecutionContext, payload: Any) -> ExecutionResult:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return ExecutionResult("ref-1", {"ok": True})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        if self.undo_error:
            raise self.undo_error

    def factory(self, action_type: ActionType, settings: Settings) -> Executor[Any]:
        return self


def run(db: Session, action: ProposedAction, flaky: FlakyExecutor, **kw: Any) -> ActionStatus:
    return execute_action(db, action.id, SETTINGS, factory=flaky.factory, **kw)


def rows(db: Session, action: ProposedAction) -> list[ActionExecution]:
    return list(
        db.scalars(
            select(ActionExecution)
            .where(ActionExecution.proposed_action_id == action.id)
            .order_by(ActionExecution.started_at)
        )
    )


class TestMockMode:
    @pytest.mark.parametrize("action_type", list(ActionType))
    def test_execute_reexecute_undo(self, db: Session, action_type: ActionType) -> None:
        action = make_action(db, action_type)
        assert execute_action(db, action.id, SETTINGS) is ActionStatus.EXECUTED
        assert execute_action(db, action.id, SETTINGS) is ActionStatus.EXECUTED
        assert len(rows(db, action)) == 1
        assert undo_action(db, action.id, SETTINGS, reviewer="admin") is ActionStatus.UNDONE
        assert [r.operation for r in rows(db, action)] == [
            ExecutionOperation.EXECUTE,
            ExecutionOperation.UNDO,
        ]
        assert event_types(db, action) == ["action.executing", "action.executed", "action.undone"]

    def test_ticket_created_once_then_closed(self, db: Session) -> None:
        action = make_action(db, ActionType.CREATE_TICKET)
        execute_action(db, action.id, SETTINGS)
        ticket = db.scalars(select(Ticket).where(Ticket.email_id == action.email_id)).one()
        assert (ticket.title, ticket.customer) == ("Export broken", "c@client.example")
        undo_action(db, action.id, SETTINGS, reviewer="admin")
        assert ticket.status is TicketStatus.CLOSED

    def test_local_lead_created_then_deleted(self, db: Session) -> None:
        action = make_action(db, ActionType.ADD_LEAD_TO_CRM)
        count = select(func.count()).where(CRMLeadLocal.email_id == action.email_id)
        execute_action(db, action.id, SETTINGS)
        assert db.scalar(count) == 1
        undo_action(db, action.id, SETTINGS, reviewer="admin")
        assert db.scalar(count) == 0


class TestExecutionService:
    @pytest.mark.parametrize("status", [s for s in ActionStatus if "approved" not in s.value])
    def test_only_approved_actions_run(self, db: Session, status: ActionStatus) -> None:
        flaky = FlakyExecutor()
        assert run(db, make_action(db, status=status), flaky) is status
        assert flaky.calls == 0

    def test_unknown_action(self, db: Session) -> None:
        with pytest.raises(LookupError):
            execute_action(db, uuid.uuid4(), SETTINGS)

    def test_retries_with_backoff_then_succeeds(self, db: Session) -> None:
        action = make_action(db)
        flaky = FlakyExecutor(ExecutorError("busy"), ExecutorError("busy"))
        waits: list[float] = []
        settings = SETTINGS.model_copy(update={"executor_backoff_seconds": 2.0})
        status = execute_action(db, action.id, settings, factory=flaky.factory, sleep=waits.append)
        assert status is ActionStatus.EXECUTED
        assert waits == [2.0, 4.0]
        assert [(r.attempt, r.status) for r in rows(db, action)] == [
            (1, ExecutionStatus.FAILED),
            (2, ExecutionStatus.FAILED),
            (3, ExecutionStatus.SUCCESS),
        ]

    def test_fails_after_three_attempts_and_can_be_retried(self, db: Session) -> None:
        action = make_action(db)
        flaky = FlakyExecutor(*[ExecutorError("down")] * 3)
        assert run(db, action, flaky) is ActionStatus.FAILED
        assert flaky.calls == 3
        assert event_types(db, action)[-1] == "action.failed"
        action.status = ActionStatus.APPROVED
        assert run(db, action, flaky) is ActionStatus.EXECUTED
        assert rows(db, action)[-1].attempt == 4

    def test_permanent_errors_are_not_retried(self, db: Session) -> None:
        flaky = FlakyExecutor(ExecutorError("bad request", retryable=False))
        assert run(db, make_action(db), flaky) is ActionStatus.FAILED
        assert flaky.calls == 1

    def test_unexpected_error_fails_cleanly_without_leaking_its_text(self, db: Session) -> None:
        action = make_action(db)
        assert run(db, action, FlakyExecutor(KeyError("private text"))) is ActionStatus.FAILED
        assert rows(db, action)[0].error == "unexpected KeyError"

    def test_invalid_stored_payload_fails(self, db: Session) -> None:
        action = make_action(db, payload={"label": "x", "send_to": "a@evil.example"})
        flaky = FlakyExecutor()
        assert run(db, action, flaky) is ActionStatus.FAILED
        assert flaky.calls == 0

    def test_prior_success_is_never_repeated(self, db: Session) -> None:
        action = make_action(db)
        flaky = FlakyExecutor()
        run(db, action, flaky)
        action.status = ActionStatus.APPROVED
        assert run(db, action, flaky) is ActionStatus.EXECUTED
        assert flaky.calls == 1

    def test_kill_switch_holds_queued_auto_actions_only(self, db: Session) -> None:
        off = SETTINGS.model_copy(update={"auto_execute_enabled": False})
        auto = make_action(db)
        assert execute_action(db, auto.id, off) is ActionStatus.PENDING_APPROVAL
        assert auto.policy_rule_ids == ["kill_switch.auto_execute_disabled"]
        assert event_types(db, auto) == ["policy.decided"]
        approved = make_action(db, status=ActionStatus.APPROVED)
        assert execute_action(db, approved.id, off) is ActionStatus.EXECUTED

    def test_recover_stuck(self, db: Session) -> None:
        stuck = make_action(db, status=ActionStatus.EXECUTING)
        fresh = make_action(db, status=ActionStatus.EXECUTING)
        stuck.updated_at = datetime.now(UTC) - timedelta(hours=1)
        db.flush()
        fresh.updated_at = datetime.now(UTC)
        db.flush()
        assert recover_stuck_actions(db, timedelta(minutes=15)) == 1
        assert stuck.status is ActionStatus.FAILED
        assert fresh.status is ActionStatus.EXECUTING


class TestUndo:
    def test_not_executed(self, db: Session) -> None:
        action = make_action(db, status=ActionStatus.PENDING_APPROVAL)
        assert undo_deadline(db, action, SETTINGS) is None
        with pytest.raises(ActionStateError, match="pending_approval"):
            undo_action(db, action.id, SETTINGS, reviewer="admin")

    def test_window_expired(self, db: Session) -> None:
        action = make_action(db)
        execute_action(db, action.id, SETTINGS)
        rows(db, action)[0].finished_at = datetime.now(UTC) - timedelta(hours=25)
        db.flush()
        with pytest.raises(ActionStateError, match="24h"):
            undo_action(db, action.id, SETTINGS, reviewer="admin")
        assert action.status is ActionStatus.EXECUTED

    def test_failure_keeps_action_executed(self, db: Session) -> None:
        action = make_action(db)
        flaky = FlakyExecutor(undo_error=ExecutorError("down"))
        run(db, action, flaky)
        with pytest.raises(ExecutorError):
            undo_action(db, action.id, SETTINGS, reviewer="admin", factory=flaky.factory)
        assert action.status is ActionStatus.EXECUTED
        assert event_types(db, action)[-1] == "action.undo_failed"


# -- live adapters ---------------------------------------------------------------------------

type Reply = tuple[int, dict[str, Any]]


class FakeHttp:
    """Stands in for httplib2 under the real Google client, recording every request."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[tuple[str, str, Any]] = []

    def request(self, uri: str, method: str = "GET", body: Any = None, **_: Any) -> Any:
        self.requests.append((method, uri, json.loads(body) if body else None))
        status, content = self.replies.pop(0)
        return httplib2.Response({"status": str(status)}), json.dumps(content).encode()

    def service(self, name: str, version: str) -> Any:
        return build(name, version, http=self, static_discovery=True)


@pytest.fixture
def ctx(db: Session) -> ExecutionContext:
    return ExecutionContext(db, uuid.uuid4(), "msg-1", "<orig@client.example>", "ab" * 32)


def payload(action_type: ActionType) -> Any:
    return validate_payload(action_type, PAYLOADS[action_type])


class TestGmailLabel:
    def test_creates_missing_label_then_applies(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {"labels": []}), (200, {"id": "L1"}), (200, {}), (200, {}))
        executor = GmailLabelExecutor(GmailClient(http.service("gmail", "v1")))
        result = executor.execute(ctx, payload(ActionType.LABEL_EMAIL))
        assert result.external_ref == "L1"
        assert http.requests[1][2]["name"] == "MailPilot/Invoice"
        assert "/messages/msg-1/modify" in http.requests[2][1]
        assert http.requests[2][2] == {"addLabelIds": ["L1"]}
        executor.undo(ctx, result)
        assert http.requests[3][2] == {"removeLabelIds": ["L1"]}

    @pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (400, False)])
    def test_errors(self, ctx: ExecutionContext, status: int, retryable: bool) -> None:
        http = FakeHttp((status, {"error": {"message": "x"}}))
        executor = GmailLabelExecutor(GmailClient(http.service("gmail", "v1")))
        with pytest.raises(ExecutorError) as info:
            executor.execute(ctx, payload(ActionType.LABEL_EMAIL))
        assert info.value.retryable is retryable


class TestGmailDraft:
    def test_saves_draft_in_thread(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {}), (200, {"id": "D1"}), (204, {}))
        executor = GmailDraftExecutor(GmailClient(http.service("gmail", "v1")))
        result = executor.execute(ctx, payload(ActionType.CREATE_REPLY_DRAFT))
        method, uri, body = http.requests[1]
        assert method == "POST"
        assert uri.split("?")[0].endswith("/users/me/drafts")
        assert body["message"]["threadId"] == "thread-1"
        mime = email.message_from_bytes(base64.urlsafe_b64decode(body["message"]["raw"]))
        assert mime["To"] == "sender@client.example"
        assert mime["In-Reply-To"] == "<orig@client.example>"
        assert mime["Cc"] is None
        assert mime["Bcc"] is None
        executor.undo(ctx, result)
        assert http.requests[2][0] == "DELETE"
        assert "/drafts/D1" in http.requests[2][1]

    def test_reuses_draft_from_earlier_attempt(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {"drafts": [{"id": "D1"}]}))
        executor = GmailDraftExecutor(GmailClient(http.service("gmail", "v1")))
        result = executor.execute(ctx, payload(ActionType.CREATE_REPLY_DRAFT))
        assert result == ExecutionResult("D1", {"draft_id": "D1", "reused": True})

    def test_undo_of_missing_draft(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((404, {}))
        executor = GmailDraftExecutor(GmailClient(http.service("gmail", "v1")))
        executor.undo(ctx, ExecutionResult("D1"))


class TestSheets:
    KEY = "ab" * 32

    def test_appends_raw_row(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {"values": [["Key"]]}), (200, {"updates": {"updatedRange": "X"}}))
        result = SheetsExecutor(http.service("sheets", "v4")).execute(
            ctx, payload(ActionType.LOG_INVOICE_TO_SHEET)
        )
        assert result.external_ref == self.KEY
        _, uri, body = http.requests[1]
        assert "/sheet-1/" in uri
        assert "valueInputOption=RAW" in uri
        row = body["values"][0]
        assert len(row) == 10
        assert row[:4] == ["Acme", "", "100", "INR"]
        assert row[-1] == self.KEY

    def test_existing_row_is_reused(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {"values": [["Key"], [self.KEY]]}))
        result = SheetsExecutor(http.service("sheets", "v4")).execute(
            ctx, payload(ActionType.LOG_INVOICE_TO_SHEET)
        )
        assert result.response["reused"]

    def test_undo_deletes_the_right_row(self, ctx: ExecutionContext) -> None:
        tabs = [
            {"properties": {"sheetId": 0, "title": "Other"}},
            {"properties": {"sheetId": 7, "title": "Invoices"}},
        ]
        http = FakeHttp(
            (200, {"values": [["Key"], [], [self.KEY]]}), (200, {"sheets": tabs}), (200, {})
        )
        result = ExecutionResult(self.KEY, {"sheet_id": "sheet-1", "sheet_range": "Invoices!A:J"})
        SheetsExecutor(http.service("sheets", "v4")).undo(ctx, result)
        assert http.requests[2][2]["requests"][0]["deleteDimension"]["range"] == {
            "sheetId": 7,
            "dimension": "ROWS",
            "startIndex": 2,
            "endIndex": 3,
        }

    def test_undo_when_row_already_gone(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {}))
        result = ExecutionResult("k", {"sheet_id": "s", "sheet_range": "A:J"})
        SheetsExecutor(http.service("sheets", "v4")).undo(ctx, result)
        assert len(http.requests) == 1

    def test_unconfigured_sheet(self, ctx: ExecutionContext) -> None:
        data = {**PAYLOADS[ActionType.LOG_INVOICE_TO_SHEET], "sheet_id": ""}
        with pytest.raises(ExecutorError, match="INVOICE_SHEET_ID"):
            SheetsExecutor(FakeHttp().service("sheets", "v4")).execute(
                ctx, validate_payload(ActionType.LOG_INVOICE_TO_SHEET, data)
            )


class TestCalendar:
    def test_tentative_hold_without_guests(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((200, {"id": "x"}), (204, {}))
        executor = CalendarExecutor(http.service("calendar", "v3"))
        result = executor.execute(ctx, payload(ActionType.CREATE_CALENDAR_HOLD))
        _, uri, body = http.requests[0]
        assert "sendUpdates=none" in uri
        assert body["status"] == "tentative"
        assert "attendees" not in body
        assert "Karthik" in body["description"]
        executor.undo(ctx, result)
        assert http.requests[1][0] == "DELETE"

    def test_conflict_means_already_created(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((409, {}))
        result = CalendarExecutor(http.service("calendar", "v3")).execute(
            ctx, payload(ActionType.CREATE_CALENDAR_HOLD)
        )
        assert result.response["reused"]

    def test_undo_when_already_deleted(self, ctx: ExecutionContext) -> None:
        http = FakeHttp((410, {}))
        CalendarExecutor(http.service("calendar", "v3")).undo(
            ctx, ExecutionResult("e", {"calendar_id": "c"})
        )


class TestHubSpot:
    def executor(self, handler: Callable[[httpx.Request], httpx.Response]) -> HubSpotExecutor:
        transport = httpx.MockTransport(handler)
        return HubSpotExecutor(httpx.Client(base_url=HUBSPOT_BASE_URL, transport=transport))

    def test_create_and_archive(self, ctx: ExecutionContext) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.method == "DELETE":
                return httpx.Response(204)
            return httpx.Response(201, json={"id": "42"})

        executor = self.executor(handler)
        result = executor.execute(ctx, payload(ActionType.ADD_LEAD_TO_CRM))
        assert result == ExecutionResult("42", {"created": True})
        properties = json.loads(seen[0].content)["properties"]
        assert properties["firstname"] == "Asha"
        assert properties["message"] == "Need: CRM setup"
        executor.undo(ctx, result)
        assert seen[1].url.path.endswith("/contacts/42")

    def test_existing_contact_is_linked_and_never_removed(self, ctx: ExecutionContext) -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(409, json={"message": "Contact exists. Existing ID: 99"})

        executor = self.executor(handler)
        result = executor.execute(ctx, payload(ActionType.ADD_LEAD_TO_CRM))
        assert result == ExecutionResult("99", {"created": False})
        executor.undo(ctx, result)
        assert calls == 1

    @pytest.mark.parametrize(("status", "retryable"), [(500, True), (429, True), (401, False)])
    def test_errors(self, ctx: ExecutionContext, status: int, retryable: bool) -> None:
        executor = self.executor(lambda _: httpx.Response(status))
        with pytest.raises(ExecutorError) as info:
            executor.execute(ctx, payload(ActionType.ADD_LEAD_TO_CRM))
        assert info.value.retryable is retryable

    def test_network_error_is_retryable(self, ctx: ExecutionContext) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        with pytest.raises(ExecutorError, match="could not reach"):
            self.executor(handler).execute(ctx, payload(ActionType.ADD_LEAD_TO_CRM))

    def test_email_is_required(self, ctx: ExecutionContext) -> None:
        data = validate_payload(ActionType.ADD_LEAD_TO_CRM, {"crm_backend": "hubspot"})
        with pytest.raises(ExecutorError, match="email address"):
            self.executor(lambda _: httpx.Response(201)).execute(ctx, data)  # type: ignore[arg-type]

    def test_client_targets_hubspot(self) -> None:
        client = build_hubspot_client("token")
        assert client.base_url.host == "api.hubapi.com"


class TestRegistry:
    def test_live_mode_without_google_token(self, tmp_path: Any) -> None:
        settings = SETTINGS.model_copy(
            update={
                "executor_mode": ExecutorMode.LIVE,
                "google_token_path": tmp_path / "missing.json",
            }
        )
        for action in (
            ActionType.LABEL_EMAIL,
            ActionType.CREATE_REPLY_DRAFT,
            ActionType.LOG_INVOICE_TO_SHEET,
            ActionType.CREATE_CALENDAR_HOLD,
        ):
            with pytest.raises(ExecutorError, match="make google-auth") as info:
                get_executor(action, settings)
            assert not info.value.retryable

    def test_hubspot_needs_a_token(self) -> None:
        live = {"executor_mode": ExecutorMode.LIVE, "crm_backend": CRMBackend.HUBSPOT}
        settings = SETTINGS.model_copy(update=live)
        with pytest.raises(ExecutorError, match="HUBSPOT_PRIVATE_APP_TOKEN"):
            get_executor(ActionType.ADD_LEAD_TO_CRM, settings)
        settings = SETTINGS.model_copy(update={**live, "hubspot_private_app_token": SecretStr("t")})
        assert isinstance(get_executor(ActionType.ADD_LEAD_TO_CRM, settings), HubSpotExecutor)
