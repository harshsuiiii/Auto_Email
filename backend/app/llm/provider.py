"""LLM provider interface. Implementations: Anthropic (default) and a deterministic mock."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from app.config import LLMProviderName
from app.db.enums import LLMPurpose


class LLMError(Exception):
    """The provider failed to return a usable response."""


class LLMRefusalError(LLMError):
    """The model declined to answer (stop_reason == "refusal")."""


class LLMInvalidOutputError(LLMError):
    """The provider rejected the model's own output as not matching the schema (retryable)."""


@dataclass(frozen=True)
class LLMRequest:
    """A single-turn request. `json_schema` switches on structured JSON output."""

    purpose: LLMPurpose
    model: str
    system: str
    user: str
    max_tokens: int
    effort: str = "low"
    json_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class LLMResponse:
    """Provider-agnostic response with the accounting needed for `llm_calls`."""

    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class LLMProvider(ABC):
    """Anything that can turn an `LLMRequest` into an `LLMResponse`."""

    name: LLMProviderName

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Run the request. Raises `LLMError` on failure."""
