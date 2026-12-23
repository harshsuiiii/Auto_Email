"""Request and response bodies of the HTTP API."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.alerts import AlertKind
from app.db.enums import (
    ActionStatus,
    ActionType,
    ApprovalDecision,
    AuditActor,
    Category,
    EmailStatus,
    ExecutionOperation,
    ExecutionStatus,
    RiskTier,
)


class ApiRequest(BaseModel):
    """Request base: unknown fields are an error."""

    model_config = ConfigDict(extra="forbid")


class ApiModel(BaseModel):
    """Response base: can be built from ORM rows."""

    model_config = ConfigDict(from_attributes=True)


# -- requests --------------------------------------------------------------------------------


class LoginRequest(ApiRequest):
    """Dashboard credentials."""

    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class EditRequest(ApiRequest):
    """Changed payload fields. The action type and destinations cannot be changed."""

    payload: dict[str, Any]


class RejectRequest(ApiRequest):
    """Optional reason for a rejection."""

    comment: str | None = Field(default=None, max_length=2000)


class ReprocessRequest(ApiRequest):
    """What the reviewer decided before processing the email again."""

    category: Category | None = None
    clear_injection: bool = False


# -- responses -------------------------------------------------------------------------------


class SessionOut(BaseModel):
    """The signed-in user and the token to send back as X-CSRF-Token."""

    username: str
    csrf_token: str


class EmailSummary(ApiModel):
    """An email without its content."""

    id: uuid.UUID
    from_address: str
    from_name: str | None
    sender_verified: bool
    subject: str
    received_at: datetime
    status: EmailStatus
    needs_review: bool
    review_reasons: list[str]
    category: Category | None = None
    confidence: float | None = None


class ActionOut(ApiModel):
    """A proposed action."""

    id: uuid.UUID
    email_id: uuid.UUID
    action_type: ActionType
    payload: dict[str, Any]
    locked_fields: list[str] = []
    risk_tier: RiskTier
    policy_rule_ids: list[str]
    policy_reasons: list[str]
    status: ActionStatus
    created_at: datetime
    updated_at: datetime
    undo_until: datetime | None = None


class ActionWithEmail(BaseModel):
    """An action plus the email it came from, for list pages."""

    action: ActionOut
    email: EmailSummary


class ExecutionOut(ApiModel):
    """One executor attempt."""

    id: uuid.UUID
    proposed_action_id: uuid.UUID
    operation: ExecutionOperation
    attempt: int
    status: ExecutionStatus
    external_ref: str | None
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class ApprovalOut(ApiModel):
    """One reviewer decision."""

    id: uuid.UUID
    proposed_action_id: uuid.UUID
    decision: ApprovalDecision
    original_payload: dict[str, Any]
    edited_payload: dict[str, Any] | None
    reviewer: str
    comment: str | None
    decided_at: datetime


class ClassificationOut(ApiModel):
    """The latest classification with its evidence."""

    category: Category
    confidence: float
    summary: str
    extracted: dict[str, Any]
    field_confidences: dict[str, float]
    evidence: dict[str, list[str]]
    evidence_failures: list[dict[str, str]]
    injection_suspected: bool
    injection_reasons: list[str]
    reviewer_cleared: bool
    model: str
    prompt_version: str
    created_at: datetime


class AuditEventOut(ApiModel):
    """One audit log entry."""

    id: int
    occurred_at: datetime
    actor: AuditActor
    event_type: str
    email_id: uuid.UUID | None
    proposed_action_id: uuid.UUID | None
    details: dict[str, Any]


class EmailDetail(BaseModel):
    """Everything known about one email."""

    email: EmailSummary
    to_addresses: list[str]
    body_text: str | None
    attachment_text: str | None
    attachments: list[dict[str, Any]]
    body_purged_at: datetime | None
    error: str | None
    classification: ClassificationOut | None
    actions: list[ActionOut]
    executions: list[ExecutionOut]
    approvals: list[ApprovalOut]
    audit: list[AuditEventOut]


class Page[T](BaseModel):
    """One page of results and the total number of matches."""

    items: list[T]
    total: int


class AuditPage(BaseModel):
    """Audit entries, newest first. Pass `next_before_id` as `before_id` for the next page."""

    items: list[AuditEventOut]
    next_before_id: int | None


class DailyMetrics(BaseModel):
    """One day of activity."""

    day: date
    emails: dict[Category, int]
    cost_usd: float


class Metrics(BaseModel):
    """Activity over the last `days` days."""

    days: int
    emails_total: int
    emails_by_status: dict[EmailStatus, int]
    emails_by_category: dict[Category, int]
    actions_by_status: dict[ActionStatus, int]
    auto_executed: int
    approved: int
    edited: int
    rejected: int
    override_rate: float | None
    failure_rate: float | None
    avg_llm_latency_ms: float | None
    total_cost_usd: float
    cost_per_email_usd: float | None
    daily: list[DailyMetrics]


class AlertOut(BaseModel):
    """A current problem."""

    kind: AlertKind
    message: str
    since: datetime | None


class PolicySettings(BaseModel):
    """Read-only view of the active policy and runtime mode."""

    auto_execute_enabled: bool
    executor_mode: str
    llm_provider: str
    classify_model: str
    draft_model: str
    crm_backend: str
    invoice_auto_limit: float
    invoice_auto_currency: str
    undo_window_hours: int
    email_body_retention_days: int
    alert_webhook_configured: bool
    base_tiers: dict[ActionType, RiskTier]
    thresholds: dict[str, float]
    financial_actions: list[ActionType]
    allowed_when_injection_suspected: list[ActionType]
    known_addresses: list[str]
    known_domains: list[str]
