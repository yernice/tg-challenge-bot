import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from challenge_bot.config import DatabaseSettings
from challenge_bot.db.session import create_engine


@pytest.fixture
def database_settings() -> DatabaseSettings:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run against a disposable PostgreSQL database")
    return DatabaseSettings(database_url=SecretStr(url), _env_file=None)


@pytest_asyncio.fixture
async def engine(database_settings: DatabaseSettings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_settings)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def migrated_database(database_settings: DatabaseSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_settings.database_url.get_secret_value())
    command.upgrade(Config("alembic.ini"), "head")
