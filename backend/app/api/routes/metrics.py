"""Aggregated activity, quality and cost numbers."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from sqlalchemy import Date, cast, func, select
from sqlalchemy.dialects.postgresql import distinct_on

from app.api.deps import DbDep, SettingsDep, UserDep
from app.db.enums import ActionStatus, ApprovalDecision, Category, EmailStatus
from app.db.models import Approval, Classification, Email, LLMCall, ProposedAction
from app.schemas.api import DailyMetrics, Metrics

router = APIRouter(prefix="/metrics", tags=["metrics"])

_RAN = (ActionStatus.EXECUTED, ActionStatus.UNDONE)


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


@router.get("")
def metrics(
    _: UserDep, db: DbDep, settings: SettingsDep, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> Metrics:
    """Numbers for the last `days` calendar days, in the configured timezone.

    Override rate is the share of reviewer decisions that changed or refused the
    proposal. Failure rate is the share of finished actions that ended in failure.
    """
    tz = ZoneInfo(settings.default_timezone)
    today = datetime.now(tz).date()
    first_day = today - timedelta(days=days - 1)
    since = datetime.combine(first_day, datetime.min.time(), tz).astimezone(UTC)

    def day_of(column: Any) -> Any:
        return cast(func.timezone(settings.default_timezone, column), Date)

    by_status: dict[EmailStatus, int] = {
        row[0]: row[1]
        for row in db.execute(
            select(Email.status, func.count())
            .where(Email.created_at >= since)
            .group_by(Email.status)
        )
    }
    latest = (
        select(Classification.email_id, Classification.category)
        .ext(distinct_on(Classification.email_id))
        .order_by(Classification.email_id, Classification.created_at.desc())
        .subquery()
    )
    by_category: dict[Category, int] = defaultdict(int)
    emails_per_day: dict[date, dict[Category, int]] = defaultdict(dict)
    email_day = day_of(Email.created_at)
    for day, category, count in db.execute(
        select(email_day, latest.c.category, func.count())
        .join(latest, latest.c.email_id == Email.id)
        .where(Email.created_at >= since)
        .group_by(email_day, latest.c.category)
    ):
        by_category[category] += count
        emails_per_day[day][category] = count

    by_action_status: dict[ActionStatus, int] = {
        row[0]: row[1]
        for row in db.execute(
            select(ProposedAction.status, func.count())
            .where(ProposedAction.created_at >= since)
            .group_by(ProposedAction.status)
        )
    }
    reviewed = select(Approval.id).where(Approval.proposed_action_id == ProposedAction.id)
    auto_executed = db.scalar(
        select(func.count(ProposedAction.id)).where(
            ProposedAction.created_at >= since,
            ProposedAction.status.in_(_RAN),
            ~reviewed.exists(),
        )
    )
    decisions: dict[ApprovalDecision, int] = {
        row[0]: row[1]
        for row in db.execute(
            select(Approval.decision, func.count())
            .where(Approval.decided_at >= since)
            .group_by(Approval.decision)
        )
    }
    approved = decisions.get(ApprovalDecision.APPROVE, 0)
    edited = decisions.get(ApprovalDecision.EDIT_AND_APPROVE, 0)
    rejected = decisions.get(ApprovalDecision.REJECT, 0)

    call_day = day_of(LLMCall.created_at)
    cost_per_day = {
        row[0]: float(row[1])
        for row in db.execute(
            select(call_day, func.sum(LLMCall.cost_usd))
            .where(LLMCall.created_at >= since)
            .group_by(call_day)
        )
    }
    latency, total_cost, emails_with_calls = db.execute(
        select(
            func.avg(LLMCall.latency_ms),
            func.coalesce(func.sum(LLMCall.cost_usd), 0),
            func.count(func.distinct(LLMCall.email_id)),
        ).where(LLMCall.created_at >= since)
    ).one()

    failed = by_action_status.get(ActionStatus.FAILED, 0)
    ran = sum(by_action_status.get(status, 0) for status in _RAN)
    return Metrics(
        days=days,
        emails_total=sum(by_status.values()),
        emails_by_status=by_status,
        emails_by_category=by_category,
        actions_by_status=by_action_status,
        auto_executed=auto_executed or 0,
        approved=approved,
        edited=edited,
        rejected=rejected,
        override_rate=_rate(edited + rejected, approved + edited + rejected),
        failure_rate=_rate(failed, failed + ran),
        avg_llm_latency_ms=float(latency) if latency is not None else None,
        total_cost_usd=float(total_cost),
        cost_per_email_usd=float(total_cost) / emails_with_calls if emails_with_calls else None,
        daily=[
            DailyMetrics(
                day=day, emails=emails_per_day.get(day, {}), cost_usd=cost_per_day.get(day, 0.0)
            )
            for day in (first_day + timedelta(days=n) for n in range(days))
        ],
    )
