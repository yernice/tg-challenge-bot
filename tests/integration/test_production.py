from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from challenge_bot import __main__ as entrypoint
from challenge_bot.config import DatabaseSettings, Settings
from challenge_bot.db.session import polling_lease


@pytest.mark.asyncio
async def test_polling_lock_excludes_a_second_replica_and_releases_on_exit(
    engine: AsyncEngine,
) -> None:
    async with polling_lease(engine):
        with pytest.raises(TimeoutError):
            async with polling_lease(engine, wait_seconds=0.2):
                pytest.fail("Both instances acquired the polling lock")

    async with polling_lease(engine, wait_seconds=1) as connection:
        assert await connection.scalar(text("SELECT 1")) == 1


@pytest.mark.asyncio
async def test_deploy_uses_same_connection_to_migrate_before_starting_bot(
    database_settings: DatabaseSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token=SecretStr("123456:fixture-token"),
        database_url=database_settings.database_url,
    )

    async def verify_schema(_settings: Settings, current_engine: AsyncEngine) -> None:
        with pytest.raises(TimeoutError):
            async with polling_lease(current_engine, wait_seconds=0.2):
                pytest.fail("Startup released its lock before polling")
        async with current_engine.connect() as connection:
            assert await connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                "0006_notifications"
            )

    poll = AsyncMock(side_effect=verify_schema)
    monkeypatch.setattr(entrypoint, "poll", poll)
    await entrypoint.run(settings, upgrade_schema=True)
    poll.assert_awaited_once()
