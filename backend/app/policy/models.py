"""Pydantic models for the policy rules file, known senders, and policy inputs/outputs."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import Settings
from app.db.enums import ActionStatus, ActionType, RiskTier


class Thresholds(BaseModel):
    """Numeric cut-offs."""

    model_config = ConfigDict(extra="forbid")

    min_field_confidence: float = Field(ge=0, le=1)
    min_classification_confidence: float = Field(ge=0, le=1)
    injection_score: int = Field(ge=1)


class PolicyRules(BaseModel):
    """Contents of rules.yaml."""

    model_config = ConfigDict(extra="forbid")

    version: int
    base_tiers: dict[ActionType, RiskTier]
    thresholds: Thresholds
    financial_actions: list[ActionType]
    allowed_when_injection_suspected: list[ActionType]

    @model_validator(mode="after")
    def _check(self) -> PolicyRules:
        missing = set(ActionType) - set(self.base_tiers)
        if missing:
            raise ValueError(f"base_tiers missing: {sorted(missing)}")
        # A config edit must not be able to open the injection gate or auto-save drafts.
        extra = set(self.allowed_when_injection_suspected) - {
            ActionType.LABEL_EMAIL,
            ActionType.NO_ACTION,
        }
        if extra:
            raise ValueError("only label_email and no_action may run on a suspected injection")
        if self.base_tiers[ActionType.CREATE_REPLY_DRAFT] is RiskTier.LOW:
            raise ValueError("create_reply_draft always requires approval")
        return self


class KnownSenders(BaseModel):
    """Senders trusted for financial actions."""

    model_config = ConfigDict(extra="forbid")

    addresses: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)

    def contains(self, address: str) -> bool:
        """True when the exact address or its exact domain is listed."""
        address = address.strip().casefold()
        domain = address.rpartition("@")[2]
        return address in {a.casefold() for a in self.addresses} or domain in {
            d.casefold() for d in self.domains
        }


class PolicyInput(BaseModel):
    """Everything the engine may look at for one action."""

    model_config = ConfigDict(frozen=True)

    action_type: ActionType
    field_confidences: dict[str, float] = Field(default_factory=dict)
    amount: Decimal | None = None
    currency: str | None = None
    sender_known: bool = False
    injection_reasons: tuple[str, ...] = ()
    injection_suspected: bool = False
    # The same kind of action already ran for this email with a different payload.
    already_executed: bool = False
    # Where the same invoice was seen before, if it came in another email too.
    duplicate_invoice: str | None = None
    # A reviewer has looked at the email and cleared the injection flag.
    reviewer_cleared: bool = False


class PolicyDecision(BaseModel):
    """Engine output: tier, resulting status, and why."""

    tier: RiskTier
    status: ActionStatus
    rule_ids: list[str]
    reasons: list[str]


@lru_cache
def load_rules(path: Path) -> PolicyRules:
    """Load and validate rules.yaml."""
    return PolicyRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache
def load_known_senders(path: Path) -> KnownSenders:
    """Load the known-senders file; a missing file means nobody is known."""
    if not path.is_file():
        return KnownSenders()
    return KnownSenders.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def rules_for(settings: Settings) -> PolicyRules:
    """Rules file named in settings."""
    return load_rules(settings.resolve_path(settings.policy_rules_path))


def known_senders_for(settings: Settings) -> KnownSenders:
    """Known-senders file named in settings."""
    return load_known_senders(settings.resolve_path(settings.known_senders_path))
