"""Settings: provider database URLs, and a complete .env.example."""

from __future__ import annotations

import pytest

from app.config import REPO_DIR, Settings


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_database_url_from_a_hosting_provider(scheme: str) -> None:
    settings = Settings(_env_file=None, database_url=f"{scheme}://u:p@host/db")
    assert settings.database_url == "postgresql+psycopg://u:p@host/db"


def test_env_example_lists_every_setting() -> None:
    example = (REPO_DIR / ".env.example").read_text(encoding="utf-8").splitlines()
    listed = {line.partition("=")[0].lower() for line in example if not line.startswith("#")}
    assert set(Settings.model_fields) <= listed


def test_webhook_needs_https_and_is_not_repeated_in_errors() -> None:
    with pytest.raises(ValueError, match="https://") as caught:
        Settings(_env_file=None, alert_webhook_url="http://hooks.example/secret-part")
    assert "secret-part" not in str(caught.value)
    assert Settings(_env_file=None, alert_webhook_url="").alert_webhook_url is None
