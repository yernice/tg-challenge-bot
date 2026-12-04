import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from secrets import randbelow
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from challenge_bot.bot import texts
from challenge_bot.bot.callbacks import ListUsers, MenuAction, MenuCallback, PreviewRoleChange
from challenge_bot.bot.routers import create_router
from challenge_bot.config import DatabaseSettings
from challenge_bot.db.models import AuditEvent, User
from challenge_bot.db.session import check_connection, create_engine
from challenge_bot.domain.users import Role, RoleAction, UserError, UserErrorReason, UserProfile
from challenge_bot.services.users import UserService

FIXED_TIME = datetime(2030, 1, 1, tzinfo=UTC)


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


@dataclass(frozen=True)
class RoleTest:
    users: UserService
    manager: int
    other_manager: int
    participant: int


@pytest_asyncio.fixture
async def roles(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[RoleTest]:
    base = 2**51 + randbelow(2**50)
    manager, other_manager, participant = base, base + 1, base + 2
    telegram_ids = (manager, other_manager, participant)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({manager, other_manager}), clock=lambda: FIXED_TIME)
    try:
        for telegram_id in telegram_ids:
            await users.register(telegram_id=telegram_id, username=None, display_name="Test User")
        yield RoleTest(users, manager, other_manager, participant)
    finally:
        async with sessions.begin() as session:
            user_ids = select(User.id).where(User.telegram_id.in_(telegram_ids))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.telegram_id.in_(telegram_ids)))


@pytest.mark.asyncio
async def test_manager_access_comes_from_configuration(
    roles: RoleTest, engine: AsyncEngine
) -> None:
    assert (await roles.users.get_profile(roles.manager)).role == Role.MANAGER
    await roles.users.require_access(roles.manager, Role.CHALLENGER)
    users_without_managers = UserService(async_sessionmaker(engine))
    assert (await users_without_managers.get_profile(roles.manager)).role == Role.PARTICIPANT
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await users_without_managers.list_users(roles.manager, 0)


@pytest.mark.asyncio
async def test_nonmanager_cannot_grant_or_read_users(roles: RoleTest) -> None:
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await roles.users.apply_change(roles.participant, roles.participant, RoleAction.GRANT)
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await roles.users.get_managed_user(roles.participant, roles.manager)
    assert (await roles.users.get_profile(roles.participant)).role == Role.PARTICIPANT


@pytest.mark.asyncio
async def test_environment_managers_are_protected(roles: RoleTest) -> None:
    for target_id in (roles.manager, roles.other_manager):
        with pytest.raises(UserError, match=UserErrorReason.PROTECTED_MANAGER):
            await roles.users.apply_change(roles.manager, target_id, RoleAction.SUSPEND)
        with pytest.raises(UserError, match=UserErrorReason.PROTECTED_MANAGER):
            await roles.users.preview_change(roles.manager, target_id, RoleAction.REVOKE)
        assert (await roles.users.get_profile(target_id)).is_suspended is False


@pytest.mark.asyncio
async def test_grant_suspend_restore_revoke_and_audit(roles: RoleTest, engine: AsyncEngine) -> None:
    users, manager, target = roles.users, roles.manager, roles.participant
    page, _ = await users.list_users(manager, 0)
    assert any(user.telegram_id == target for user in page)
    assert (await users.preview_change(manager, target, RoleAction.GRANT)).role == Role.PARTICIPANT
    assert (await users.apply_change(manager, target, RoleAction.GRANT)).role == Role.CHALLENGER
    await users.require_access(target, Role.CHALLENGER)
    with pytest.raises(UserError, match=UserErrorReason.CHANGE_OUTDATED):
        await users.apply_change(manager, target, RoleAction.GRANT)

    assert (await users.apply_change(manager, target, RoleAction.SUSPEND)).is_suspended
    with pytest.raises(UserError, match=UserErrorReason.SUSPENDED):
        await users.require_access(target, Role.PARTICIPANT)
    profile = await users.register(telegram_id=target, username="new_name", display_name="New Name")
    assert profile.is_suspended
    assert profile.username is None
    assert profile.display_name == "Test User"

    assert not (await users.apply_change(manager, target, RoleAction.UNSUSPEND)).is_suspended
    await users.require_access(target, Role.CHALLENGER)
    profile = await users.register(telegram_id=target, username="new_name", display_name="New Name")
    assert profile.username == "new_name"
    assert profile.role == Role.CHALLENGER
    assert (await users.apply_change(manager, target, RoleAction.REVOKE)).role == Role.PARTICIPANT
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await users.require_access(target, Role.CHALLENGER)

    async with async_sessionmaker(engine)() as session:
        actor_id = await session.scalar(select(User.id).where(User.telegram_id == manager))
        target_id = await session.scalar(select(User.id).where(User.telegram_id == target))
        events = await session.scalars(
            select(AuditEvent).where(AuditEvent.target_id == target_id).order_by(AuditEvent.id)
        )
        expected_actions = (
            RoleAction.GRANT,
            RoleAction.SUSPEND,
            RoleAction.UNSUSPEND,
            RoleAction.REVOKE,
        )
        assert [
            (event.actor_user_id, event.target_type, event.action, event.created_at, event.details)
            for event in events
        ] == [(actor_id, "user", action.value, FIXED_TIME, {}) for action in expected_actions]


@pytest.mark.asyncio
async def test_simultaneous_grants_only_record_one_change(roles: RoleTest) -> None:
    outcomes = await asyncio.gather(
        roles.users.apply_change(roles.manager, roles.participant, RoleAction.GRANT),
        roles.users.apply_change(roles.other_manager, roles.participant, RoleAction.GRANT),
        return_exceptions=True,
    )
    assert [result.role for result in outcomes if isinstance(result, UserProfile)] == [
        Role.CHALLENGER
    ]
    assert [result.reason for result in outcomes if isinstance(result, UserError)] == [
        UserErrorReason.CHANGE_OUTDATED
    ]


@pytest.mark.asyncio
async def test_forged_and_stale_callbacks_use_database_authorization(
    roles: RoleTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = TelegramUser(id=roles.participant, is_bot=False, first_name="Test")
    message = Message(
        message_id=1,
        date=FIXED_TIME,
        chat=Chat(id=user.id, type="private"),
        text="Test menu",
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
    async with Bot("123456:fixture-token") as bot:
        request = AsyncMock()
        monkeypatch.setattr(bot.session, "make_request", request)

        async def press(data: str) -> None:
            request.reset_mock()
            await dispatcher.feed_update(
                bot,
                Update(
                    update_id=1,
                    callback_query=CallbackQuery(
                        id="fixture-query",
                        from_user=user,
                        chat_instance="chat",
                        message=message,
                        data=data,
                    ),
                ),
                users=roles.users,
            )
            request.assert_awaited_once()
            answer = request.await_args.args[1]
            assert isinstance(answer, AnswerCallbackQuery)
            assert answer.show_alert
            assert answer.text == texts.ERROR_MESSAGES[UserErrorReason.PERMISSION_DENIED]

        await press(ListUsers(page=0).pack())
        await press(PreviewRoleChange(telegram_id=user.id, action=RoleAction.GRANT).pack())
        assert (await roles.users.get_profile(user.id)).role == Role.PARTICIPANT
        await roles.users.apply_change(roles.manager, user.id, RoleAction.GRANT)
        await roles.users.apply_change(roles.manager, user.id, RoleAction.REVOKE)
        await press(MenuCallback(action=MenuAction.CREATE_CHALLENGE).pack())
