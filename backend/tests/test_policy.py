"""Policy engine: each rule, escalation path, and rules-file validation."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.db.enums import ActionStatus, ActionType, RiskTier
from app.policy.engine import evaluate
from app.policy.models import (
    KnownSenders,
    PolicyDecision,
    PolicyInput,
    PolicyRules,
    known_senders_for,
    load_known_senders,
    rules_for,
)

SETTINGS = get_settings()
RULES = rules_for(SETTINGS)


def decide(action: ActionType, settings: Settings = SETTINGS, **kwargs: Any) -> PolicyDecision:
    return evaluate(PolicyInput(action_type=action, **kwargs), RULES, settings)


def invoice(**kwargs: Any) -> PolicyDecision:
    data: dict[str, Any] = {
        "amount": Decimal("18450"),
        "currency": "INR",
        "sender_known": True,
        "field_confidences": {"amount": 0.95},
    }
    return decide(ActionType.LOG_INVOICE_TO_SHEET, **{**data, **kwargs})


@pytest.mark.parametrize(
    ("action", "tier", "status"),
    [
        (ActionType.NO_ACTION, RiskTier.LOW, ActionStatus.AUTO_APPROVED),
        (ActionType.LABEL_EMAIL, RiskTier.LOW, ActionStatus.AUTO_APPROVED),
        (ActionType.CREATE_TICKET, RiskTier.LOW, ActionStatus.AUTO_APPROVED),
        (ActionType.ADD_LEAD_TO_CRM, RiskTier.MEDIUM, ActionStatus.PENDING_APPROVAL),
        (ActionType.CREATE_CALENDAR_HOLD, RiskTier.MEDIUM, ActionStatus.PENDING_APPROVAL),
        (ActionType.CREATE_REPLY_DRAFT, RiskTier.MEDIUM, ActionStatus.PENDING_APPROVAL),
    ],
)
def test_base_tiers(action: ActionType, tier: RiskTier, status: ActionStatus) -> None:
    decision = decide(action)
    assert (decision.tier, decision.status) == (tier, status)
    assert decision.rule_ids == [f"base.{action.value}"]
    assert len(decision.reasons) == len(decision.rule_ids)


def test_invoice_from_known_sender_under_limit_is_automatic() -> None:
    assert invoice().status is ActionStatus.AUTO_APPROVED


def test_low_field_confidence_raises_one_tier() -> None:
    decision = decide(ActionType.CREATE_TICKET, field_confidences={"product": 0.84, "x": 0.9})
    assert decision.tier is RiskTier.MEDIUM
    assert "confidence.field_below_threshold" in decision.rule_ids
    assert "product (0.84)" in decision.reasons[-1]


def test_confidence_at_threshold_does_not_escalate() -> None:
    decision = decide(ActionType.CREATE_TICKET, field_confidences={"product": 0.85})
    assert decision.tier is RiskTier.LOW


def test_medium_raises_to_high_and_caps_there() -> None:
    assert decide(ActionType.ADD_LEAD_TO_CRM, field_confidences={"a": 0}).tier is RiskTier.HIGH
    both = invoice(sender_known=False, field_confidences={"amount": 0.1}, amount=Decimal("9e9"))
    assert both.tier is RiskTier.HIGH


def test_unknown_sender_raises_financial_actions_only() -> None:
    decision = invoice(sender_known=False)
    assert decision.tier is RiskTier.MEDIUM
    assert "sender.unknown_for_financial" in decision.rule_ids
    assert decide(ActionType.CREATE_TICKET, sender_known=False).tier is RiskTier.LOW


@pytest.mark.parametrize(
    ("amount", "tier"),
    [("50000", RiskTier.LOW), ("50000.01", RiskTier.HIGH), ("240000", RiskTier.HIGH)],
)
def test_invoice_limit_boundary(amount: str, tier: RiskTier) -> None:
    assert invoice(amount=Decimal(amount)).tier is tier


def test_invoice_limit_is_configurable() -> None:
    settings = SETTINGS.model_copy(update={"invoice_auto_limit": Decimal(100)})
    decision = invoice(settings=settings)
    assert "invoice.over_limit" in decision.rule_ids


@pytest.mark.parametrize("currency", ["USD", None])
def test_other_or_unknown_currency_is_high(currency: str | None) -> None:
    decision = invoice(currency=currency, amount=Decimal(1))
    assert decision.tier is RiskTier.HIGH
    assert "invoice.other_currency" in decision.rule_ids


@pytest.mark.parametrize("action", list(ActionType))
def test_injection_blocks_everything_but_labels(action: ActionType) -> None:
    decision = decide(action, injection_suspected=True, injection_reasons=("says ignore rules",))
    if action in (ActionType.LABEL_EMAIL, ActionType.NO_ACTION):
        assert decision.status is ActionStatus.AUTO_APPROVED
    else:
        assert decision.tier is RiskTier.BLOCKED
        assert decision.status is ActionStatus.BLOCKED
        assert "says ignore rules" in decision.reasons[-1]


@pytest.mark.parametrize("action", list(ActionType))
def test_reviewer_cleared_injection_never_runs_automatically(action: ActionType) -> None:
    decision = decide(action, injection_suspected=True, reviewer_cleared=True, sender_known=True)
    assert decision.status is ActionStatus.PENDING_APPROVAL


def test_action_that_already_ran_needs_approval() -> None:
    decision = decide(ActionType.CREATE_TICKET, already_executed=True)
    assert decision.tier is RiskTier.HIGH
    assert "duplicate.already_executed" in decision.rule_ids
    assert decide(ActionType.LABEL_EMAIL, already_executed=True).tier is RiskTier.LOW


def test_invoice_seen_in_another_email_needs_approval() -> None:
    why = "invoice INV-1 was already logged"
    decision = decide(ActionType.LOG_INVOICE_TO_SHEET, sender_known=True, duplicate_invoice=why)
    assert (decision.tier, decision.status) == (RiskTier.HIGH, ActionStatus.PENDING_APPROVAL)
    assert decision.rule_ids[-1] == "duplicate.same_invoice"
    assert decision.reasons[-1] == why


@pytest.mark.parametrize("action", list(ActionType))
def test_kill_switch_forces_approval(action: ActionType) -> None:
    settings = SETTINGS.model_copy(update={"auto_execute_enabled": False})
    decision = decide(action, settings=settings, sender_known=True)
    assert decision.status is ActionStatus.PENDING_APPROVAL


class TestRulesFile:
    def raw(self) -> dict[str, Any]:
        path = SETTINGS.resolve_path(SETTINGS.policy_rules_path)
        data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data

    def test_missing_base_tier_rejected(self) -> None:
        data = self.raw()
        del data["base_tiers"]["create_ticket"]
        with pytest.raises(ValidationError, match="create_ticket"):
            PolicyRules.model_validate(data)

    def test_unknown_action_or_key_rejected(self) -> None:
        data = self.raw()
        data["base_tiers"]["send_email"] = "low"
        with pytest.raises(ValidationError):
            PolicyRules.model_validate(data)
        with pytest.raises(ValidationError):
            PolicyRules.model_validate({**self.raw(), "typo": 1})

    def test_rules_cannot_open_the_injection_gate(self) -> None:
        data = self.raw()
        data["allowed_when_injection_suspected"].append("create_ticket")
        with pytest.raises(ValidationError, match="suspected injection"):
            PolicyRules.model_validate(data)

    def test_rules_cannot_auto_approve_drafts(self) -> None:
        data = self.raw()
        data["base_tiers"]["create_reply_draft"] = "low"
        with pytest.raises(ValidationError, match="always requires approval"):
            PolicyRules.model_validate(data)


class TestKnownSenders:
    def test_exact_address_and_domain(self) -> None:
        known = KnownSenders(addresses=["Billing@Acme.in"], domains=["trusted.com"])
        assert known.contains("billing@acme.in")
        assert known.contains("anyone@TRUSTED.com")
        assert not known.contains("other@acme.in")
        assert not known.contains("x@sub.trusted.com")
        assert not known.contains("x@nottrusted.com")
        assert not known.contains("billing@acme.in.evil.com")

    def test_files(self, tmp_path: Path) -> None:
        assert known_senders_for(SETTINGS).contains("billing@acmecloud.in")
        assert not load_known_senders(tmp_path / "missing.yaml").contains("a@b.c")
