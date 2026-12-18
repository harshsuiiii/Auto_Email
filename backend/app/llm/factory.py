"""Build the configured LLM provider."""

from __future__ import annotations

from app.config import LLMProviderName, Settings
from app.llm.provider import LLMError, LLMProvider


def get_provider(settings: Settings, name: LLMProviderName | None = None) -> LLMProvider:
    """Return the provider named in settings (or `name`, used by the eval runner)."""
    chosen = name or settings.llm_provider
    if chosen is LLMProviderName.MOCK:
        from app.llm.mock_provider import MockProvider

        return MockProvider(settings.default_timezone)
    provider: LLMProvider
    if chosen is LLMProviderName.GROQ:
        from app.llm.groq_provider import GroqProvider

        if settings.groq_api_key is None:
            raise LLMError("LLM_PROVIDER=groq needs GROQ_API_KEY")
        provider = GroqProvider(settings.groq_api_key.get_secret_value())
    else:
        from app.llm.anthropic_provider import AnthropicProvider

        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        provider = AnthropicProvider(key, refusal_fallback=settings.llm_refusal_fallback)
    if settings.langfuse_enabled:
        from app.llm.langfuse_tracing import LangfuseTracingProvider

        provider = LangfuseTracingProvider(provider, settings)
    return provider
