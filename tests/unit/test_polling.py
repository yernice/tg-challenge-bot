import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.methods import GetMe, GetUpdates, TelegramMethod
from aiogram.types import User
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from challenge_bot import __main__ as entrypoint
from challenge_bot.config import Settings
from challenge_bot.services.notifications import NotificationService


@pytest.mark.asyncio
async def test_shutdown_stops_polling_before_closing_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    polling_started = asyncio.Event()
    polling_stopped = asyncio.Event()
    worker_stopped = asyncio.Event()
    engine = MagicMock(spec=AsyncEngine)
    check_connection = AsyncMock()
    monkeypatch.setattr(entrypoint, "create_engine", lambda settings: engine)
    monkeypatch.setattr(entrypoint, "check_connection", check_connection)

    class FakeWorker:
        def __init__(self, notifications: NotificationService) -> None:
            assert isinstance(notifications, NotificationService)

        async def run(self, stop: asyncio.Event) -> None:
            await stop.wait()
            worker_stopped.set()

    monkeypatch.setattr(entrypoint, "ReminderWorker", FakeWorker)

    async def request(
        _session: AiohttpSession,
        _bot: Bot,
        method: TelegramMethod[object],
        **_kwargs: object,
    ) -> User:
        if isinstance(method, GetMe):
            return User(id=123456, is_bot=True, first_name="Fixture Bot")
        assert isinstance(method, GetUpdates)
        polling_started.set()
        try:
            return await asyncio.Future[User]()
        finally:
            polling_stopped.set()

    async def close(_session: AiohttpSession) -> None:
        assert polling_stopped.is_set()
        assert worker_stopped.is_set()

    monkeypatch.setattr(AiohttpSession, "make_request", request)
    monkeypatch.setattr(AiohttpSession, "close", close)
    settings = Settings(
        _env_file=None,
        bot_token=SecretStr("123456:fixture-token"),
        database_url=SecretStr("postgresql+asyncpg://localhost/fixture_db"),
        manager_telegram_ids=frozenset(),
        default_timezone="UTC",
        log_level="INFO",
    )

    bot_task = asyncio.create_task(entrypoint.run(settings))
    try:
        await asyncio.wait_for(polling_started.wait(), timeout=5)
    finally:
        bot_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(bot_task, timeout=5)

    check_connection.assert_awaited_once_with(engine)
    engine.dispose.assert_awaited_once()
