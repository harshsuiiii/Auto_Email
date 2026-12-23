"""Read-only view of the policy and runtime settings. Never returns secrets."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import SettingsDep, UserDep
from app.policy.models import known_senders_for, rules_for
from app.schemas.api import PolicySettings

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/policy")
def policy(_: UserDep, settings: SettingsDep) -> PolicySettings:
    """The active policy. It is changed through env vars and rules.yaml, not through the API."""
    rules = rules_for(settings)
    known = known_senders_for(settings)
    return PolicySettings(
        auto_execute_enabled=settings.auto_execute_enabled,
        executor_mode=settings.executor_mode.value,
        llm_provider=settings.llm_provider.value,
        classify_model=settings.classify_model_for(settings.llm_provider),
        draft_model=settings.draft_model_for(settings.llm_provider),
        crm_backend=settings.crm_backend.value,
        invoice_auto_limit=float(settings.invoice_auto_limit),
        invoice_auto_currency=settings.invoice_auto_currency,
        undo_window_hours=settings.undo_window_hours,
        email_body_retention_days=settings.email_body_retention_days,
        alert_webhook_configured=settings.alert_webhook_url is not None,
        base_tiers=rules.base_tiers,
        thresholds=rules.thresholds.model_dump(),
        financial_actions=rules.financial_actions,
        allowed_when_injection_suspected=rules.allowed_when_injection_suspected,
        known_addresses=known.addresses,
        known_domains=known.domains,
    )
