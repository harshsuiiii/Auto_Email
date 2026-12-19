"""Maps each action type to exactly one executor. There is no generic dispatch."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.config import CRMBackend, ExecutorMode, Settings
from app.db.enums import ActionType
from app.executors.base import Executor, ExecutorError
from app.executors.calendar import CalendarExecutor
from app.executors.crm_hubspot import HubSpotExecutor, build_hubspot_client
from app.executors.crm_local import LocalCRMExecutor
from app.executors.gmail_draft import GmailDraftExecutor
from app.executors.gmail_label import GmailLabelExecutor
from app.executors.mocks import MockExecutor, NoActionExecutor
from app.executors.sheets import SheetsExecutor
from app.executors.tickets import TicketExecutor
from app.ingestion.gmail_client import GmailClient
from app.ingestion.google_auth import GoogleAuthError, build_service

type ExecutorFactory = Callable[[ActionType, Settings], Executor[Any]]


def _live(action_type: ActionType, settings: Settings) -> Executor[Any]:
    match action_type:
        case ActionType.LABEL_EMAIL:
            return GmailLabelExecutor(GmailClient(build_service(settings, "gmail", "v1")))
        case ActionType.CREATE_REPLY_DRAFT:
            return GmailDraftExecutor(GmailClient(build_service(settings, "gmail", "v1")))
        case ActionType.LOG_INVOICE_TO_SHEET:
            return SheetsExecutor(build_service(settings, "sheets", "v4"))
        case ActionType.CREATE_CALENDAR_HOLD:
            return CalendarExecutor(build_service(settings, "calendar", "v3"))
        case ActionType.ADD_LEAD_TO_CRM:
            if settings.hubspot_private_app_token is None:
                raise ExecutorError("HUBSPOT_PRIVATE_APP_TOKEN is not configured", retryable=False)
            token = settings.hubspot_private_app_token.get_secret_value()
            return HubSpotExecutor(build_hubspot_client(token))
        case _:
            raise ExecutorError(f"no executor for {action_type}", retryable=False)


def get_executor(action_type: ActionType, settings: Settings) -> Executor[Any]:
    """Executor for `action_type`. Tickets and the local CRM are internal, so never mocked."""
    if action_type is ActionType.NO_ACTION:
        return NoActionExecutor()
    if action_type is ActionType.CREATE_TICKET:
        return TicketExecutor()
    if action_type is ActionType.ADD_LEAD_TO_CRM and settings.crm_backend is CRMBackend.LOCAL:
        return LocalCRMExecutor()
    if settings.executor_mode is ExecutorMode.MOCK:
        return MockExecutor(action_type)
    try:
        return _live(action_type, settings)
    except GoogleAuthError as exc:
        raise ExecutorError(str(exc), retryable=False) from exc
