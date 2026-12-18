"""Which actions each category may lead to."""

from __future__ import annotations

from app.db.enums import ActionType, Category

CANDIDATE_ACTIONS: dict[Category, tuple[ActionType, ...]] = {
    Category.INVOICE: (ActionType.LABEL_EMAIL, ActionType.LOG_INVOICE_TO_SHEET),
    Category.SUPPORT_REQUEST: (
        ActionType.LABEL_EMAIL,
        ActionType.CREATE_TICKET,
        ActionType.CREATE_REPLY_DRAFT,
    ),
    Category.MEETING_REQUEST: (
        ActionType.LABEL_EMAIL,
        ActionType.CREATE_CALENDAR_HOLD,
        ActionType.CREATE_REPLY_DRAFT,
    ),
    Category.SALES_LEAD: (
        ActionType.LABEL_EMAIL,
        ActionType.ADD_LEAD_TO_CRM,
        ActionType.CREATE_REPLY_DRAFT,
    ),
    Category.OTHER: (ActionType.LABEL_EMAIL,),
}

LABEL_NAMES: dict[Category, str] = {
    Category.INVOICE: "Invoice",
    Category.SUPPORT_REQUEST: "Support",
    Category.MEETING_REQUEST: "Meeting",
    Category.SALES_LEAD: "Lead",
    Category.OTHER: "Other",
}


def effective_category(category: Category, confidence: float, minimum: float) -> Category:
    """Uncertain classifications are treated as `other`, so they are only labeled."""
    return Category.OTHER if confidence < minimum else category
