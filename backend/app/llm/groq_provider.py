"""Groq implementation of `LLMProvider` (chat completions with strict JSON-schema output)."""

from __future__ import annotations

import time
from typing import Any

import groq

from app.config import LLMProviderName
from app.llm.provider import (
    LLMError,
    LLMInvalidOutputError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
)

# Returned (as HTTP 400) when a generation does not satisfy the requested JSON schema.
_INVALID_OUTPUT_CODE = "json_validate_failed"


def _error_code(exc: groq.APIStatusError) -> str:
    """Machine-readable error code; the message is avoided because it can echo email text."""
    body = exc.body if isinstance(exc.body, dict) else {}
    error = body.get("error", body)
    return str(error.get("code") or "unknown") if isinstance(error, dict) else "unknown"


class GroqProvider(LLMProvider):
    """Calls open-weight models hosted on Groq through the official SDK.

    Structured output needs a model that supports strict schemas (the gpt-oss family).
    The SDK retries rate limits and transient errors, honouring `retry-after`.
    """

    name = LLMProviderName.GROQ

    def __init__(
        self, api_key: str, *, timeout_seconds: float = 60.0, max_retries: int = 5
    ) -> None:
        self._client = groq.Groq(api_key=api_key, timeout=timeout_seconds, max_retries=max_retries)

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Send one request; raise `LLMError` for API errors and truncation."""
        kwargs: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "max_completion_tokens": request.max_tokens,
            "reasoning_effort": request.effort,
        }
        if request.json_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": f"mailpilot_{request.purpose.value}",
                    "strict": True,
                    "schema": request.json_schema,
                },
            }
        started = time.perf_counter()
        try:
            completion = self._client.chat.completions.create(**kwargs)
        except groq.RateLimitError as exc:
            raise LLMError("rate limited by the Groq API") from exc
        except groq.AuthenticationError as exc:
            raise LLMError("Groq authentication failed; check GROQ_API_KEY") from exc
        except groq.APIStatusError as exc:
            code = _error_code(exc)
            message = f"Groq API error {exc.status_code} ({code})"
            if code == _INVALID_OUTPUT_CODE:
                raise LLMInvalidOutputError(message) from exc
            raise LLMError(message) from exc
        except groq.APIConnectionError as exc:
            raise LLMError("could not reach the Groq API") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        choice = completion.choices[0]
        if choice.finish_reason == "length":
            raise LLMError("response truncated at max_tokens")
        usage = completion.usage
        return LLMResponse(
            text=choice.message.content or "",
            model=completion.model,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=latency_ms,
        )
