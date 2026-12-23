"""Application configuration. Every secret, ID and threshold comes from the environment."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Environment(StrEnum):
    """Deployment environment."""

    DEV = "dev"
    PROD = "prod"


class LLMProviderName(StrEnum):
    """Which LLM provider implementation to use."""

    ANTHROPIC = "anthropic"
    GROQ = "groq"
    MOCK = "mock"


# (classification model, draft model) used when LLM_*_MODEL is blank.
DEFAULT_MODELS: dict[LLMProviderName, tuple[str, str]] = {
    LLMProviderName.ANTHROPIC: ("claude-haiku-5-5", "claude-sonnet-5-5"),
    LLMProviderName.GROQ: ("openai/gpt-oss-120b", "openai/gpt-oss-120b"),
    LLMProviderName.MOCK: ("mock-classifier", "mock-drafter"),
}


class ExecutorMode(StrEnum):
    """Whether executors call real services or mocks."""

    MOCK = "mock"
    LIVE = "live"


class CRMBackend(StrEnum):
    """Where sales leads are stored."""

    HUBSPOT = "hubspot"
    LOCAL = "local"


class Settings(BaseSettings):
    """All runtime configuration, loaded from env vars (and `.env` for local dev)."""

    model_config = SettingsConfigDict(
        env_file=(REPO_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # a rejected value can be a secret
    )

    environment: Environment = Environment.DEV
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://mailpilot:mailpilot@localhost:5432/mailpilot"
    redis_url: str = "redis://localhost:6379/0"

    # LLM
    llm_provider: LLMProviderName = LLMProviderName.MOCK
    anthropic_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    llm_classify_model: str = ""
    llm_draft_model: str = ""
    llm_classify_effort: str = "low"
    llm_draft_effort: str = "medium"
    llm_classify_max_tokens: int = 4096
    llm_draft_max_tokens: int = 2048
    classify_prompt_version: str = "v1"
    draft_prompt_version: str = "v1"
    llm_refusal_fallback: bool = True
    reply_signature: str = "The MailPilot team"
    langfuse_enabled: bool = False
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    # Google
    google_oauth_client_secrets_path: Path = Path("secrets/client_secret.json")
    google_token_path: Path = Path("secrets/google_token.json")
    google_token_json: SecretStr | None = None
    gmail_watch_label: str = "INBOX"
    gmail_label_prefix: str = "MailPilot"
    poll_interval_seconds: int = Field(default=60, ge=10)
    gmail_initial_fetch_limit: int = Field(default=25, ge=1, le=500)
    invoice_sheet_id: str = ""
    invoice_sheet_range: str = "Invoices!A:J"
    calendar_id: str = "primary"

    # CRM
    crm_backend: CRMBackend = CRMBackend.LOCAL
    hubspot_private_app_token: SecretStr | None = None

    # Execution + policy
    executor_mode: ExecutorMode = ExecutorMode.MOCK
    auto_execute_enabled: bool = True
    invoice_auto_limit: Decimal = Decimal("50000")
    invoice_auto_currency: str = "INR"
    policy_rules_path: Path = Path("app/policy/rules.yaml")
    known_senders_path: Path = Path("config/known_senders.yaml")
    executor_max_attempts: int = Field(default=3, ge=1, le=10)
    executor_backoff_seconds: float = Field(default=2.0, ge=0)
    undo_window_hours: int = Field(default=24, ge=0)
    redispatch_after_minutes: int = Field(default=2, ge=1)
    stuck_after_minutes: int = Field(default=15, ge=1)

    # Alerts
    alert_webhook_url: SecretStr | None = None
    alert_after_minutes: int = Field(default=10, ge=2)
    alert_cooldown_minutes: int = Field(default=60, ge=1)

    # Parsing
    max_input_chars: int = Field(default=12000, ge=500)
    max_attachment_mb: float = Field(default=10, gt=0)
    max_stored_chars: int = Field(default=200_000, ge=1000)
    email_body_retention_days: int = Field(default=30, ge=1)
    default_timezone: str = "Asia/Kolkata"
    default_meeting_minutes: int = Field(default=30, ge=5, le=480)

    # Dashboard auth
    admin_username: str = "admin"
    admin_password_hash: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    session_max_age_seconds: int = 43200
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 300
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @field_validator("alert_webhook_url")
    @classmethod
    def _https_only(cls, value: SecretStr | None) -> SecretStr | None:
        if value and not value.get_secret_value().startswith("https://"):
            raise ValueError("must start with https://")
        return value

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, value: str) -> str:
        """Hosting providers hand out URLs without the driver name."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value.removeprefix(prefix)
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator(
        "anthropic_api_key",
        "groq_api_key",
        "alert_webhook_url",
        "google_token_json",
        "hubspot_private_app_token",
        "langfuse_public_key",
        "langfuse_secret_key",
        mode="before",
    )
    @classmethod
    def _empty_secret_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def is_dev(self) -> bool:
        """True when running in the dev environment."""
        return self.environment == Environment.DEV

    def classify_model_for(self, provider: LLMProviderName) -> str:
        """Configured classification model, or the provider's default."""
        return self.llm_classify_model or DEFAULT_MODELS[provider][0]

    def draft_model_for(self, provider: LLMProviderName) -> str:
        """Configured draft model, or the provider's default."""
        return self.llm_draft_model or DEFAULT_MODELS[provider][1]

    def resolve_path(self, path: Path) -> Path:
        """Resolve a configured path; relative paths are relative to the backend directory."""
        return path if path.is_absolute() else BACKEND_DIR / path


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings()
