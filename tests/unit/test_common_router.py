from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from challenge_bot.bot import keyboards, texts
from challenge_bot.bot.callbacks import (
    EnrollmentAction,
    EnrollmentPanel,
    FindUser,
    ListUsers,
    MenuAction,
    MenuCallback,
    PreviewRoleChange,
    ReminderAction,
    ReminderPanel,
)
from challenge_bot.bot.routers import create_router
from challenge_bot.domain.users import Role, RoleAction, UserError, UserErrorReason, UserProfile
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.notifications import NotificationService
from challenge_bot.services.users import UserService

TELEGRAM_ID = 4_000_000_001
PARTICIPANT = UserProfile(TELEGRAM_ID, "fixture_user", "Test User", Role.PARTICIPANT, False)


@pytest.fixture
def dispatcher() -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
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


def callback_update(data: str, chat_type: ChatType = ChatType.PRIVATE) -> Update:
    message = update("Current screen", chat_type).message
    assert message is not None and message.from_user is not None
    return Update(
        update_id=2,
        callback_query=CallbackQuery(
            id="fixture-query",
            from_user=message.from_user,
            chat_instance="fixture-chat",
            message=message,
            data=data,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/help", "/privacy"])
async def test_privacy_contact_is_visible(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock], command: str
) -> None:
    bot, request = telegram
    await dispatcher.feed_update(bot, update(command), privacy_contact="SupportContact")
    response = request.await_args.args[1]
    assert isinstance(response, SendMessage)
    assert "contact @SupportContact" in response.text


@pytest.mark.asyncio
async def test_unexpected_update_error_is_sanitized(
    dispatcher: Dispatcher,
    telegram: tuple[Bot, AsyncMock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)
    users.get_profile.side_effect = RuntimeError("private update text")
    await dispatcher.feed_update(bot, update("/menu"), users=users)
    response = request.await_args.args[1]
    assert isinstance(response, SendMessage)
    assert response.text == texts.UNEXPECTED_ERROR
    assert "Telegram update failed (RuntimeError)" in caplog.text
    assert "private update text" not in caplog.text


@pytest.mark.asyncio
async def test_notification_settings_route_and_explicit_mute_action(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock]
) -> None:
    bot, request = telegram
    notifications = AsyncMock(spec=NotificationService)
    notifications.global_setting.return_value = True
    notifications.membership_setting.return_value = ("Reading", True)
    await dispatcher.feed_update(
        bot,
        callback_update(MenuCallback(action=MenuAction.SETTINGS).pack()),
        notifications=notifications,
    )
    notifications.global_setting.assert_awaited_once_with(TELEGRAM_ID, None)
    method = request.await_args.args[1]
    assert isinstance(method, EditMessageText)
    assert "Reminders are on" in method.text
    assert method.reply_markup.inline_keyboard[0][0].text == "Turn reminders off"

    mute = ReminderPanel(action=ReminderAction.DISABLE, challenge_id=12)
    await dispatcher.feed_update(bot, callback_update(mute.pack()), notifications=notifications)
    notifications.membership_setting.assert_awaited_once_with(TELEGRAM_ID, 12, True)
    method = request.await_args.args[1]
    assert isinstance(method, EditMessageText)
    assert "Challenge notifications are muted" in method.text
    assert method.reply_markup.inline_keyboard[0][0].text == "Unmute challenge"
    back = method.reply_markup.inline_keyboard[1][0].callback_data
    assert back == EnrollmentPanel(action=EnrollmentAction.DETAILS, challenge_id=12).pack()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "response", "clears_state"),
    [
        ("/start", f"{texts.START}\n\n{texts.menu(PARTICIPANT)}", True),
        ("/menu", texts.menu(PARTICIPANT), True),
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
    users.register.return_value = PARTICIPANT
    users.get_profile.return_value = PARTICIPANT
    state = dispatcher.fsm.get_context(bot=bot, chat_id=TELEGRAM_ID, user_id=TELEGRAM_ID)
    await state.set_state("example")
    await state.set_data({"temporary_input": True})

    await dispatcher.feed_update(
        bot, update(command), users=users, memberships=AsyncMock(spec=MembershipService)
    )

    request.assert_awaited_once()
    method = request.await_args.args[1]
    assert isinstance(method, SendMessage)
    assert method.chat_id == TELEGRAM_ID
    assert method.text == response
    if command in {"/start", "/menu"}:
        assert method.reply_markup == keyboards.main_menu(PARTICIPANT)
    assert await state.get_state() == (None if clears_state else "example")
    assert await state.get_data() == ({} if clears_state else {"temporary_input": True})
    if command == "/start":
        users.register.assert_awaited_once_with(
            telegram_id=TELEGRAM_ID, username="fixture_user", display_name="Test User"
        )
    else:
        users.register.assert_not_awaited()
    if command == "/menu":
        users.get_profile.assert_awaited_once_with(TELEGRAM_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/start", "/menu", "/help", "/cancel"])
async def test_group_commands_are_ignored(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock], command: str
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)

    await dispatcher.feed_update(bot, update(command, ChatType.SUPERGROUP), users=users)

    users.register.assert_not_awaited()
    users.get_profile.assert_not_awaited()
    request.assert_not_awaited()


@pytest.mark.parametrize(
    ("role", "suspended", "extra"),
    [
        (Role.PARTICIPANT, False, []),
        (Role.CHALLENGER, False, ["Manage challenges", "Create challenge"]),
        (
            Role.MANAGER,
            False,
            ["Manage challenges", "Create challenge", "Users & roles", "All challenges"],
        ),
        (Role.CHALLENGER, True, []),
    ],
)
def test_menu_labels(role: Role, suspended: bool, extra: list[str]) -> None:
    profile = UserProfile(TELEGRAM_ID, None, "User", role, suspended)
    keyboard = keyboards.main_menu(profile)

    assert [button.text for row in keyboard.inline_keyboard for button in row] == (
        ["Help"] if suspended else ["My challenges", "Find challenge", "Settings", "Help", *extra]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "chat_type"),
    [
        ("role:999999999999999999999:grant_challenger", ChatType.PRIVATE),
        ("unknown:callback", ChatType.PRIVATE),
        (ListUsers(page=0).pack(), ChatType.SUPERGROUP),
    ],
)
async def test_invalid_or_group_callbacks_are_answered_without_access(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock], data: str, chat_type: ChatType
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)

    await dispatcher.feed_update(bot, callback_update(data, chat_type), users=users)

    request.assert_awaited_once()
    method = request.await_args.args[1]
    assert isinstance(method, AnswerCallbackQuery)
    assert method.text == texts.STALE_BUTTON
    assert users.mock_calls == []


@pytest.mark.asyncio
async def test_confirmations_are_single_use_and_only_apply_after_confirmation(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock]
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)
    users.preview_change.return_value = PARTICIPANT
    users.apply_change.return_value = UserProfile(
        TELEGRAM_ID, "fixture_user", "Test User", Role.CHALLENGER, False
    )
    action = PreviewRoleChange(telegram_id=TELEGRAM_ID, action=RoleAction.GRANT)
    await dispatcher.feed_update(bot, callback_update(action.pack()), users=users)

    users.apply_change.assert_not_awaited()
    prompt = request.await_args.args[1]
    assert isinstance(prompt, EditMessageText)
    assert prompt.reply_markup is not None
    confirm_button = prompt.reply_markup.inline_keyboard[0][0]
    assert confirm_button.text == texts.CONFIRM
    assert confirm_button.callback_data is not None
    confirmation = callback_update(confirm_button.callback_data)

    await dispatcher.feed_update(bot, confirmation, users=users)
    await dispatcher.feed_update(bot, confirmation, users=users)

    users.apply_change.assert_awaited_once_with(TELEGRAM_ID, TELEGRAM_ID, RoleAction.GRANT)
    answer = request.await_args.args[1]
    assert isinstance(answer, AnswerCallbackQuery)
    assert answer.text == texts.EXPIRED_CONFIRMATION


@pytest.mark.asyncio
async def test_manager_lookup_uses_numeric_id_and_rechecks_access(
    dispatcher: Dispatcher, telegram: tuple[Bot, AsyncMock]
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)
    users.get_managed_user.return_value = PARTICIPANT
    await dispatcher.feed_update(bot, callback_update(FindUser().pack()), users=users)
    await dispatcher.feed_update(bot, update("not a numeric ID"), users=users)
    assert request.await_args.args[1].text == texts.INVALID_ID
    users.get_managed_user.assert_not_awaited()

    users.get_managed_user.side_effect = UserError(UserErrorReason.PERMISSION_DENIED)
    await dispatcher.feed_update(bot, update(str(TELEGRAM_ID)), users=users)

    users.get_managed_user.assert_awaited_once_with(TELEGRAM_ID, TELEGRAM_ID)
    assert (
        request.await_args.args[1].text == texts.ERROR_MESSAGES[UserErrorReason.PERMISSION_DENIED]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error_message", "sends_new_message"),
    [
        ("Bad Request: message is not modified", False),
        ("Bad Request: message to edit not found", True),
    ],
)
async def test_menu_handles_telegram_message_edit_errors(
    dispatcher: Dispatcher,
    telegram: tuple[Bot, AsyncMock],
    error_message: str,
    sends_new_message: bool,
) -> None:
    bot, request = telegram
    users = AsyncMock(spec=UserService)
    users.get_profile.return_value = PARTICIPANT
    edit = EditMessageText(text=texts.menu(PARTICIPANT))
    request.side_effect = [True, TelegramBadRequest(method=edit, message=error_message), True]

    await dispatcher.feed_update(
        bot, callback_update(MenuCallback(action=MenuAction.HOME).pack()), users=users
    )

    methods = [type(call.args[1]) for call in request.await_args_list]
    expected = [AnswerCallbackQuery, EditMessageText]
    if sends_new_message:
        expected.append(SendMessage)
    assert methods == expected
