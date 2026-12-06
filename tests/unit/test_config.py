from pathlib import Path

import pytest
from pydantic import ValidationError

from challenge_bot.config import DatabaseSettings, Settings

TEST_BOT_TOKEN = "123456:fixture-token"
TEST_DATABASE_URL = "postgresql+asyncpg://fixture:fixture-password@localhost/fixture_db"


@pytest.fixture(autouse=True)
def settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOT_TOKEN", TEST_BOT_TOKEN)
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    for name in ("MANAGER_TELEGRAM_IDS", "DEFAULT_TIMEZONE", "LOG_LEVEL", "PRIVACY_CONTACT"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_and_secret_redaction() -> None:
    settings = Settings(_env_file=None)

    assert settings.manager_telegram_ids == frozenset()
    assert settings.default_timezone == "Asia/Almaty"
    assert settings.log_level == "INFO"
    assert TEST_BOT_TOKEN not in repr(settings)
    assert TEST_DATABASE_URL not in repr(settings)


def test_dotenv_and_environment_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "BOT_TOKEN=123456:from-file\n"
        "MANAGER_TELEGRAM_IDS=1234567890, 9876543210, 1234567890\n"
        "DEFAULT_TIMEZONE=Asia/Qyzylorda\n"
        "LOG_LEVEL=debug\n"
        "POSTGRES_PASSWORD=fixture-compose-setting\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("BOT_TOKEN")
    monkeypatch.setenv("LOG_LEVEL", "warning")

    settings = Settings(_env_file=env_file)

    assert settings.bot_token.get_secret_value() == "123456:from-file"
    assert settings.manager_telegram_ids == frozenset({1234567890, 9876543210})
    assert settings.default_timezone == "Asia/Qyzylorda"
    assert settings.log_level == "WARNING"


def test_empty_manager_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANAGER_TELEGRAM_IDS", " ")

    assert Settings(_env_file=None).manager_telegram_ids == frozenset()


@pytest.mark.parametrize(
    ("name", "invalid", "field"),
    [
        ("BOT_TOKEN", "", "bot_token"),
        ("BOT_TOKEN", "invalid-fixture-token", "bot_token"),
        ("DATABASE_URL", "invalid-fixture-url", "database_url"),
        ("DATABASE_URL", "postgresql+psycopg://localhost/fixture_db", "database_url"),
        ("DATABASE_URL", "postgresql+asyncpg://localhost", "database_url"),
        ("MANAGER_TELEGRAM_IDS", "123,,456", "manager_telegram_ids"),
        ("MANAGER_TELEGRAM_IDS", "0", "manager_telegram_ids"),
        ("MANAGER_TELEGRAM_IDS", str(2**63), "manager_telegram_ids"),
        ("DEFAULT_TIMEZONE", "Unknown/Zone", "default_timezone"),
        ("LOG_LEVEL", "VERBOSE", "log_level"),
        ("PRIVACY_CONTACT", "https://example.test", "privacy_contact"),
    ],
)
def test_invalid_settings(
    monkeypatch: pytest.MonkeyPatch, name: str, invalid: str, field: str
) -> None:
    monkeypatch.setenv(name, invalid)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert error.value.errors()[0]["loc"][0] == field
    if invalid and field in {"bot_token", "database_url"}:
        assert invalid not in str(error.value)


def test_migration_settings_only_require_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOT_TOKEN")

    assert DatabaseSettings(_env_file=None).database_url.get_secret_value() == TEST_DATABASE_URL

    with pytest.raises(ValidationError, match="bot_token"):
        Settings(_env_file=None)


def test_host_postgresql_url_and_privacy_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL.replace("+asyncpg", ""))
    monkeypatch.setenv("PRIVACY_CONTACT", " @ExampleTeam ")
    settings = Settings(_env_file=None)
    assert settings.database_url.get_secret_value() == TEST_DATABASE_URL
    assert settings.privacy_contact == "ExampleTeam"
