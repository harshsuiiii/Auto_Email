"""Optional Langfuse tracing (LANGFUSE_ENABLED=true). Sends metadata only, never email content."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.llm.provider import LLMProvider, LLMRequest, LLMResponse

logger = logging.getLogger(__name__)


class LangfuseTracingProvider(LLMProvider):
    """Wraps another provider and reports each call as a Langfuse generation."""

    def __init__(self, inner: LLMProvider, settings: Settings) -> None:
        from langfuse import Langfuse

        self.name = inner.name
        self._inner = inner
        self._client = Langfuse(
            public_key=settings.langfuse_public_key.get_secret_value()
            if settings.langfuse_public_key
            else None,
            secret_key=settings.langfuse_secret_key.get_secret_value()
            if settings.langfuse_secret_key
            else None,
            host=settings.langfuse_host,
        )

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Delegate, then report model/tokens/latency. Tracing failures never break the call."""
        response = self._inner.complete(request)
        try:
            end = datetime.now(UTC)
            self._client.generation(
                name=f"mailpilot.{request.purpose.value}",
                model=response.model,
                start_time=end - timedelta(milliseconds=response.latency_ms),
                end_time=end,
                usage={"input": response.input_tokens, "output": response.output_tokens},
                metadata={"effort": request.effort, "structured": request.json_schema is not None},
            )
            self._client.flush()
        except Exception as exc:  # tracing is best-effort
            logger.warning("Langfuse tracing failed: %s", type(exc).__name__)
        return response
