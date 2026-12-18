"""Closed enumerations shared by the database, schemas and policy engine."""

from __future__ import annotations

from enum import StrEnum


class EmailStatus(StrEnum):
    """Lifecycle of an ingested email."""

    NEW = "new"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"
    SKIPPED = "skipped"


class Category(StrEnum):
    """The only categories the classifier may return."""

    INVOICE = "invoice"
    SUPPORT_REQUEST = "support_request"
    MEETING_REQUEST = "meeting_request"
    SALES_LEAD = "sales_lead"
    OTHER = "other"


class ActionType(StrEnum):
    """The fixed action allowlist. Nothing outside this enum can ever be executed."""

    LABEL_EMAIL = "label_email"
    LOG_INVOICE_TO_SHEET = "log_invoice_to_sheet"
    CREATE_TICKET = "create_ticket"
    ADD_LEAD_TO_CRM = "add_lead_to_crm"
    CREATE_CALENDAR_HOLD = "create_calendar_hold"
    CREATE_REPLY_DRAFT = "create_reply_draft"
    NO_ACTION = "no_action"


class RiskTier(StrEnum):
    """Risk tier assigned by the policy engine, ordered low -> high; blocked is terminal."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    BLOCKED = "blocked"


class ActionStatus(StrEnum):
    """Lifecycle of a proposed action."""

    PENDING_APPROVAL = "pending_approval"
    AUTO_APPROVED = "auto_approved"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    UNDONE = "undone"
    BLOCKED = "blocked"


class ApprovalDecision(StrEnum):
    """Reviewer decision on a proposed action."""

    APPROVE = "approve"
    EDIT_AND_APPROVE = "edit_and_approve"
    REJECT = "reject"


class ExecutionStatus(StrEnum):
    """Outcome of one executor attempt."""

    SUCCESS = "success"
    FAILED = "failed"


class ExecutionOperation(StrEnum):
    """Whether an execution row records a forward run or an undo."""

    EXECUTE = "execute"
    UNDO = "undo"


class AuditActor(StrEnum):
    """Who caused an audit event."""

    SYSTEM = "system"
    LLM = "llm"
    POLICY = "policy"
    USER = "user"
    EXECUTOR = "executor"


class LLMPurpose(StrEnum):
    """Why an LLM call was made."""

    CLASSIFY = "classify"
    DRAFT = "draft"


class TicketStatus(StrEnum):
    """Internal ticket state."""

    OPEN = "open"
    CLOSED = "closed"


class Urgency(StrEnum):
    """Support request urgency."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
