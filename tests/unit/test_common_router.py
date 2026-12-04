from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.enums import ChatType
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update, User

from challenge_bot.bot import texts
from challenge_bot.bot.routers import common
from challenge_bot.services.users import UserService

TELEGRAM_ID = 4_000_000_001


@pytest.fixture
def dispatcher() -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(common.create_router())
    return dispatcher


@pytest_asyncio.fixture
async def telegram(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[Bot, AsyncMock]]:
    async with Bot("123456:fixture-token") as bot:
        request = AsyncMock()
        monkeypatch.setattr(bot.session, "make_request", request)
        yield bot, request


def update(text: str, chat_type: ChatType = ChatType.PRIVATE) -> Update:
    return Update(
        update_id=1,
        message=Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=TELEGRAM_ID if chat_type == ChatType.PRIVATE else -100, type=chat_type),
            from_user=User(
                id=TELEGRAM_ID,
                is_bot=False,
                first_name="Test",
                last_name="User",
                username="fixture_user",
            ),
            text=text,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "response", "clears_state"),
    [
        ("/start", texts.START, True),
        ("/help", texts.HELP, False),
        ("/cancel", texts.CANCEL, True),
    ],
)
async def test_private_commands(
    dispatcher: Dispatcher,
    telegram: tuple[Bot, AsyncMock],
    command: str,
    response: str,
    clears_state: bool,
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)
    state = dispatcher.fsm.get_context(bot=bot, chat_id=TELEGRAM_ID, user_id=TELEGRAM_ID)
    await state.set_state("example")
    await state.set_data({"temporary_input": True})

    await dispatcher.feed_update(bot, update(command), users=users)

    request.assert_awaited_once()
    method = request.await_args.args[1]
    assert isinstance(method, SendMessage)
    assert method.chat_id == TELEGRAM_ID
    assert method.text == response
    assert await state.get_state() == (None if clears_state else "example")
    assert await state.get_data() == ({} if clears_state else {"temporary_input": True})
    if command == "/start":
        users.register.assert_awaited_once_with(
            telegram_id=TELEGRAM_ID, username="fixture_user", display_name="Test User"
        )
    else:
        users.register.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/start", "/help", "/cancel"])
async def test_group_commands_are_ignored(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock], command: str
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)

    await dispatcher.feed_update(bot, update(command, ChatType.SUPERGROUP), users=users)

    users.register.assert_not_awaited()
    request.assert_not_awaited()
