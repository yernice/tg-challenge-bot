import os
from collections.abc import AsyncIterator
from secrets import randbelow

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from challenge_bot.config import DatabaseSettings
from challenge_bot.db.models import User
from challenge_bot.db.session import check_connection, create_engine
from challenge_bot.services.users import UserService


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


@pytest.mark.asyncio
async def test_database_connection(engine: AsyncEngine) -> None:
    await check_connection(engine)


@pytest.mark.asyncio
@pytest.mark.usefixtures("migrated_database")
async def test_registration_survives_new_engine_and_updates_metadata(
    database_settings: DatabaseSettings, engine: AsyncEngine
) -> None:
    telegram_id = 2**51 + randbelow(2**50)
    sessions = async_sessionmaker(engine)
    query = select(User).where(User.telegram_id == telegram_id)

    try:
        await UserService(sessions).register(
            telegram_id=telegram_id, username="first_username", display_name="First Name"
        )
        async with sessions() as session:
            first = (await session.scalars(query)).one()
        assert first.username == "first_username"
        assert first.display_name == "First Name"
        assert first.created_at.utcoffset() is not None

        restarted_engine = create_engine(database_settings)
        try:
            restarted_sessions = async_sessionmaker(restarted_engine)
            await UserService(restarted_sessions).register(
                telegram_id=telegram_id, username=None, display_name="Updated Name"
            )
            async with restarted_sessions() as session:
                latest = (await session.scalars(query)).one()
        finally:
            await restarted_engine.dispose()

        assert latest.id == first.id
        assert latest.created_at == first.created_at
        assert latest.updated_at >= first.updated_at
        assert latest.username is None
        assert latest.display_name == "Updated Name"
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(User).where(User.telegram_id == telegram_id))
