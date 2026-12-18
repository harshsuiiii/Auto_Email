"""LLM call records: built for every call (success or failure) and persisted to `llm_calls`."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.enums import LLMPurpose
from app.db.models import LLMCall
from app.llm.cost import cost_usd
from app.llm.provider import LLMResponse


@dataclass(frozen=True)
class LLMCallRecord:
    """Accounting for one provider call."""

    purpose: LLMPurpose
    provider: str
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    success: bool
    error: str | None = None

    @classmethod
    def from_response(
        cls,
        response: LLMResponse,
        *,
        purpose: LLMPurpose,
        provider: str,
        prompt_version: str,
        success: bool = True,
        error: str | None = None,
    ) -> LLMCallRecord:
        """Record a call that returned a response (which may still fail validation)."""
        return cls(
            purpose=purpose,
            provider=provider,
            model=response.model,
            prompt_version=prompt_version,
            input_tokens=response.input_tokens
            + response.cache_read_tokens
            + response.cache_write_tokens,
            output_tokens=response.output_tokens,
            cost_usd=cost_usd(response),
            latency_ms=response.latency_ms,
            success=success,
            error=error,
        )

    @classmethod
    def failure(
        cls,
        *,
        purpose: LLMPurpose,
        provider: str,
        model: str,
        prompt_version: str,
        latency_ms: int,
        error: str,
    ) -> LLMCallRecord:
        """Record a call that raised before returning a response."""
        return cls(
            purpose, provider, model, prompt_version, 0, 0, Decimal(0), latency_ms, False, error
        )


def persist_call(session: Session, record: LLMCallRecord, email_id: uuid.UUID | None) -> LLMCall:
    """Insert an `llm_calls` row for `record`."""
    row = LLMCall(
        email_id=email_id,
        purpose=record.purpose,
        provider=record.provider,
        model=record.model,
        prompt_version=record.prompt_version,
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        cost_usd=record.cost_usd,
        latency_ms=record.latency_ms,
        success=record.success,
        error=record.error,
    )
    session.add(row)
    session.flush()
    return row
