"""SQLAlchemy 2.0 ORM models. Schema changes go through Alembic migrations."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.db.enums import (
    ActionStatus,
    ActionType,
    ApprovalDecision,
    AuditActor,
    Category,
    EmailStatus,
    ExecutionOperation,
    ExecutionStatus,
    LLMPurpose,
    RiskTier,
    TicketStatus,
    Urgency,
)


def pg_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    """Native Postgres enum storing the enum *values* (lowercase strings)."""
    return SAEnum(
        enum_cls,
        name=name,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class Base(DeclarativeBase):
    """Declarative base for all models."""

    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Email(Base):
    """An ingested email. Bodies are stored sanitized and purged after the retention period."""

    __tablename__ = "emails"

    id: Mapped[uuid.UUID] = _uuid_pk()
    gmail_message_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    thread_id: Mapped[str | None] = mapped_column(String(255))
    from_address: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    from_name: Mapped[str | None] = mapped_column(String(255))
    sender_verified: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
        doc="Gmail reported a DMARC pass for the From address.",
    )
    rfc_message_id: Mapped[str | None] = mapped_column(
        String(998), doc="Message-ID header, used to thread reply drafts."
    )
    to_addresses: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    subject: Mapped[str] = mapped_column(Text, default="", nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    body_text: Mapped[str | None] = mapped_column(Text, doc="Full sanitized text (for display).")
    body_latest: Mapped[str | None] = mapped_column(
        Text, doc="Newest message only, quoted reply chain removed (used for classification)."
    )
    attachment_text: Mapped[str | None] = mapped_column(Text, doc="Extracted PDF text.")
    attachments_meta: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    sanitization: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    body_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[EmailStatus] = mapped_column(
        pg_enum(EmailStatus, "email_status"), default=EmailStatus.NEW, nullable=False, index=True
    )
    error: Mapped[str | None] = mapped_column(Text)
    needs_review: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False, index=True
    )
    review_reasons: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    classifications: Mapped[list[Classification]] = relationship(
        back_populates="email", order_by="Classification.created_at"
    )
    proposed_actions: Mapped[list[ProposedAction]] = relationship(
        back_populates="email", order_by="ProposedAction.created_at"
    )


class LLMCall(Base):
    """One request to an LLM provider, with tokens, cost and latency."""

    __tablename__ = "llm_calls"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emails.id"), index=True)
    purpose: Mapped[LLMPurpose] = mapped_column(pg_enum(LLMPurpose, "llm_purpose"), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(20), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Classification(Base):
    """Validated classification + extraction for an email (one per processing run)."""

    __tablename__ = "classifications"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("emails.id"), nullable=False, index=True)
    category: Mapped[Category] = mapped_column(pg_enum(Category, "category"), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    summary: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    extracted: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    field_confidences: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    evidence_failures: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    injection_suspected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    injection_reasons: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    reviewer_cleared: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
        doc="A reviewer reprocessed the email and cleared the injection flag.",
    )
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(20), nullable=False)
    llm_call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("llm_calls.id"))
    created_at: Mapped[datetime] = _created_at()

    email: Mapped[Email] = relationship(back_populates="classifications")


class ProposedAction(Base):
    """An action proposed by deterministic code and tiered by the policy engine."""

    __tablename__ = "proposed_actions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("emails.id"), nullable=False, index=True)
    classification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("classifications.id"), nullable=False
    )
    action_type: Mapped[ActionType] = mapped_column(
        pg_enum(ActionType, "action_type"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    risk_tier: Mapped[RiskTier] = mapped_column(pg_enum(RiskTier, "risk_tier"), nullable=False)
    policy_rule_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    policy_reasons: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[ActionStatus] = mapped_column(
        pg_enum(ActionStatus, "action_status"), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    email: Mapped[Email] = relationship(back_populates="proposed_actions")
    classification: Mapped[Classification] = relationship()
    executions: Mapped[list[ActionExecution]] = relationship(
        back_populates="proposed_action", order_by="ActionExecution.started_at"
    )
    approvals: Mapped[list[Approval]] = relationship(
        back_populates="proposed_action", order_by="Approval.decided_at"
    )


class Approval(Base):
    """A reviewer decision; original vs edited payload is kept as training/eval data."""

    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    proposed_action_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("proposed_actions.id"), nullable=False, index=True
    )
    decision: Mapped[ApprovalDecision] = mapped_column(
        pg_enum(ApprovalDecision, "approval_decision"), nullable=False
    )
    original_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    edited_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reviewer: Mapped[str] = mapped_column(String(255), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    proposed_action: Mapped[ProposedAction] = relationship(back_populates="approvals")


class ActionExecution(Base):
    """One executor attempt (forward or undo)."""

    __tablename__ = "action_executions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    proposed_action_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("proposed_actions.id"), nullable=False, index=True
    )
    operation: Mapped[ExecutionOperation] = mapped_column(
        pg_enum(ExecutionOperation, "execution_operation"),
        default=ExecutionOperation.EXECUTE,
        nullable=False,
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ExecutionStatus] = mapped_column(
        pg_enum(ExecutionStatus, "execution_status"), nullable=False
    )
    external_ref: Mapped[str | None] = mapped_column(String(512))
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    proposed_action: Mapped[ProposedAction] = relationship(back_populates="executions")


class AuditEvent(Base):
    """Append-only audit log. A database trigger rejects UPDATE and DELETE."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    actor: Mapped[AuditActor] = mapped_column(pg_enum(AuditActor, "audit_actor"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    email_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emails.id"), index=True)
    proposed_action_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("proposed_actions.id"), index=True
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)


class Ticket(Base):
    """Internal ticketing table (the default target of create_ticket)."""

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    email_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emails.id"), index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    customer: Mapped[str | None] = mapped_column(String(320))
    product: Mapped[str | None] = mapped_column(String(255))
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    urgency: Mapped[Urgency] = mapped_column(pg_enum(Urgency, "urgency"), nullable=False)
    status: Mapped[TicketStatus] = mapped_column(
        pg_enum(TicketStatus, "ticket_status"), default=TicketStatus.OPEN, nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class CRMLeadLocal(Base):
    """Fallback CRM table used when CRM_BACKEND=local."""

    __tablename__ = "crm_leads_local"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emails.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320))
    company: Mapped[str | None] = mapped_column(String(255))
    need: Mapped[str | None] = mapped_column(Text)
    budget: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()


class SyncState(Base):
    """Small key/value store for ingestion cursors (e.g. the last Gmail historyId)."""

    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = _updated_at()
