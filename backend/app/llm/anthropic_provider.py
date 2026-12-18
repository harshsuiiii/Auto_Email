"""Anthropic implementation of `LLMProvider` (Messages API with structured output)."""

from __future__ import annotations

import logging
import time
from typing import Any

import anthropic

from app.config import LLMProviderName
from app.llm.provider import LLMError, LLMProvider, LLMRefusalError, LLMRequest, LLMResponse

logger = logging.getLogger(__name__)

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_CAPABLE = {
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    """Calls Claude through the official SDK. The SDK retries transient errors itself."""

    name = LLMProviderName.ANTHROPIC

    def __init__(
        self,
        api_key: str | None,
        *,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        refusal_fallback: bool = True,
    ) -> None:
        # With api_key=None the SDK resolves credentials itself (env var or `ant auth login`).
        self._client = anthropic.Anthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=max_retries
        )
        self._refusal_fallback = refusal_fallback

    def _call(self, request: LLMRequest) -> Any:
        output_config: dict[str, Any] = {"effort": request.effort}
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        kwargs: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "output_config": output_config,
            "cache_control": {"type": "ephemeral"},
        }
        if self._refusal_fallback and request.model in _FALLBACK_CAPABLE:
            return self._client.beta.messages.create(
                **kwargs, betas=[_FALLBACK_BETA], fallbacks="default"
            )
        return self._client.messages.create(**kwargs)

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send one request; raise `LLMError` for API errors, refusals and truncation."""
        started = time.perf_counter()
        try:
            message = self._call(request)
        except anthropic.RateLimitError as exc:
            raise LLMError("rate limited by the Anthropic API") from exc
        except anthropic.AuthenticationError as exc:
            raise LLMError("Anthropic authentication failed; check ANTHROPIC_API_KEY") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic API error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("could not reach the Anthropic API") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        if message.stop_reason == "refusal":
            raise LLMRefusalError("the model declined to process this email")
        if message.stop_reason == "max_tokens":
            raise LLMError("response truncated at max_tokens")
        text = next((block.text for block in message.content if block.type == "text"), "")
        usage = message.usage
        return LLMResponse(
            text=text,
            model=message.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=latency_ms,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
        )
