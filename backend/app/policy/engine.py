"""Deterministic policy engine. The LLM never sees or influences this code path directly."""

from __future__ import annotations

from app.config import Settings
from app.db.enums import ActionStatus, ActionType, RiskTier
from app.policy.models import PolicyDecision, PolicyInput, PolicyRules

_ORDER = [RiskTier.LOW, RiskTier.MEDIUM, RiskTier.HIGH]


def _raise(tier: RiskTier) -> RiskTier:
    """One tier up, capped at high (blocked is only reached through the injection rule)."""
    return _ORDER[min(_ORDER.index(tier) + 1, len(_ORDER) - 1)]


def evaluate(data: PolicyInput, rules: PolicyRules, settings: Settings) -> PolicyDecision:
    """Assign a risk tier and status to one proposed action, with every rule that fired."""
    action = data.action_type
    tier = rules.base_tiers[action]
    rule_ids = [f"base.{action.value}"]
    reasons = [f"base tier for {action.value} is {tier.value}"]

    def fire(rule_id: str, reason: str) -> None:
        rule_ids.append(rule_id)
        reasons.append(reason)

    if data.injection_suspected and not data.reviewer_cleared:
        why = "; ".join(data.injection_reasons) or "flagged by the model"
        if action not in rules.allowed_when_injection_suspected:
            fire("injection.blocked", f"possible prompt injection: {why}")
            return PolicyDecision(
                tier=RiskTier.BLOCKED,
                status=ActionStatus.BLOCKED,
                rule_ids=rule_ids,
                reasons=reasons,
            )
        fire("injection.label_only", f"possible prompt injection, labeling is still safe: {why}")

    threshold = rules.thresholds.min_field_confidence
    weak = {k: v for k, v in data.field_confidences.items() if v < threshold}
    if weak:
        tier = _raise(tier)
        listed = ", ".join(f"{name} ({value:.2f})" for name, value in sorted(weak.items()))
        fire("confidence.field_below_threshold", f"low-confidence or missing fields: {listed}")

    if action in rules.financial_actions and not data.sender_known:
        tier = _raise(tier)
        fire("sender.unknown_for_financial", "sender is not a verified known sender")

    if action is ActionType.LOG_INVOICE_TO_SHEET and data.amount is not None:
        limit, currency = settings.invoice_auto_limit, settings.invoice_auto_currency
        if data.currency != currency:
            tier = RiskTier.HIGH
            fire(
                "invoice.other_currency",
                f"currency is {data.currency or 'unknown'}, the limit is set in {currency}",
            )
        elif data.amount > limit:
            tier = RiskTier.HIGH
            fire(
                "invoice.over_limit",
                f"amount {data.amount} {currency} is over the {limit} {currency} limit",
            )

    if data.already_executed and action is not ActionType.LABEL_EMAIL:
        tier = RiskTier.HIGH
        fire("duplicate.already_executed", f"{action.value} already ran for this email")

    if data.duplicate_invoice:
        tier = RiskTier.HIGH
        fire("duplicate.same_invoice", data.duplicate_invoice)

    if tier is not RiskTier.LOW:
        return PolicyDecision(
            tier=tier, status=ActionStatus.PENDING_APPROVAL, rule_ids=rule_ids, reasons=reasons
        )
    if data.reviewer_cleared:
        fire("injection.reviewer_cleared", "injection flag cleared by a reviewer, approval needed")
        return PolicyDecision(
            tier=RiskTier.MEDIUM,
            status=ActionStatus.PENDING_APPROVAL,
            rule_ids=rule_ids,
            reasons=reasons,
        )
    if not settings.auto_execute_enabled:
        fire("kill_switch.auto_execute_disabled", "automatic execution is switched off")
        return PolicyDecision(
            tier=tier, status=ActionStatus.PENDING_APPROVAL, rule_ids=rule_ids, reasons=reasons
        )
    return PolicyDecision(
        tier=tier, status=ActionStatus.AUTO_APPROVED, rule_ids=rule_ids, reasons=reasons
    )
