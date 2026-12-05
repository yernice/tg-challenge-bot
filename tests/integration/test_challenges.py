from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from secrets import randbelow

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery, EditMessageText, GetMe, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser
from argon2 import PasswordHasher
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from challenge_bot.bot import challenge_texts as strings
from challenge_bot.bot import texts
from challenge_bot.bot.callbacks import MenuAction, MenuCallback
from challenge_bot.bot.routers import create_router
from challenge_bot.db.models import Activity, AuditEvent, Challenge, User
from challenge_bot.domain.challenges import (
    ActivityField,
    ChallengeAction,
    ChallengeDetails,
    ChallengeError,
    ChallengeErrorReason,
    ChallengeField,
    Lifecycle,
)
from challenge_bot.domain.users import RoleAction, UserError, UserErrorReason
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.users import UserService


@dataclass(slots=True)
class Accounts:
    sessions: async_sessionmaker
    users: UserService
    owner: int
    other: int
    manager: int
    visitor: int
    now: datetime = datetime(2030, 1, 1, tzinfo=UTC)

    def service(self) -> ChallengeService:
        return ChallengeService(self.sessions, self.users, "Asia/Almaty", clock=lambda: self.now)


@pytest_asyncio.fixture
async def accounts(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[Accounts]:
    base = 2**51 + randbelow(2**49)
    owner, other, manager, visitor = range(base, base + 4)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({manager}))
    try:
        for telegram_id in (owner, other, manager, visitor):
            await users.register(telegram_id=telegram_id, username=None, display_name="Test User")
        await users.apply_change(manager, owner, RoleAction.GRANT)
        await users.apply_change(manager, other, RoleAction.GRANT)
        yield Accounts(sessions, users, owner, other, manager, visitor)
    finally:
        async with sessions.begin() as session:
            user_ids = select(User.id).where(User.telegram_id.between(base, base + 3))
            challenge_ids = select(Challenge.id).where(Challenge.owner_id.in_(user_ids))
            await session.execute(delete(Activity).where(Activity.challenge_id.in_(challenge_ids)))
            await session.execute(delete(Challenge).where(Challenge.owner_id.in_(user_ids)))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.telegram_id.between(base, base + 3)))


def activity(name: str = "Reading", *, target: str = "100") -> dict[ActivityField, str]:
    return {
        ActivityField.NAME: name,
        ActivityField.DESCRIPTION: "",
        ActivityField.UNIT: "pages",
        ActivityField.FREQUENCY: "daily",
        ActivityField.TARGET: target,
        ActivityField.QUICK_AMOUNTS: "25, 50, 100",
    }


async def completed_draft(service: ChallengeService, owner: int) -> ChallengeDetails:
    draft = await service.create_draft(owner, "Reading club")
    challenge_id = draft.summary.id
    await service.set_dates(owner, challenge_id, "2030-01-03", "2030-01-08")
    await service.set_field(owner, challenge_id, ChallengeField.CAPACITY, "25")
    return await service.add_activity(owner, challenge_id, activity())


@pytest.mark.asyncio
async def test_validation_and_activity_edits(accounts: Accounts) -> None:
    service, owner = accounts.service(), accounts.owner
    draft = await service.create_draft(owner, " Test challenge ")
    challenge_id = draft.summary.id
    assert draft.summary.name == "Test challenge"
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.INCOMPLETE):
        await service.preview_action(owner, challenge_id, ChallengeAction.PUBLISH)

    invalid_fields = (
        (ChallengeField.START_DATE, "2030-02-30", ChallengeErrorReason.INVALID_DATE),
        (ChallengeField.START_DATE, "20300101", ChallengeErrorReason.INVALID_DATE),
        (ChallengeField.CAPACITY, "0", ChallengeErrorReason.INVALID_CAPACITY),
        (ChallengeField.CAPACITY, "501", ChallengeErrorReason.INVALID_CAPACITY),
        (ChallengeField.TIMEZONE, "Planet/Mars", ChallengeErrorReason.INVALID_TIMEZONE),
    )
    for field, value, error in invalid_fields:
        with pytest.raises(ChallengeError, match=error):
            await service.set_field(owner, challenge_id, field, value)
    for start, end in (("2030-01-03", "2030-01-02"), ("2030-01-03", "2031-01-04")):
        with pytest.raises(ChallengeError, match=ChallengeErrorReason.INVALID_RANGE):
            await service.set_dates(owner, challenge_id, start, end)
    for target in ("0", "10.5", "1000001"):
        with pytest.raises(ChallengeError, match=ChallengeErrorReason.INVALID_TARGET):
            await service.add_activity(owner, challenge_id, activity(target=target))
    duplicate_amounts = activity()
    duplicate_amounts[ActivityField.QUICK_AMOUNTS] = "25, 25"
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.INVALID_PRESETS):
        await service.add_activity(owner, challenge_id, duplicate_amounts)

    draft = await service.add_activity(owner, challenge_id, activity("Straße"))
    activity_id = draft.activities[0].id
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.DUPLICATE_ACTIVITY):
        await service.add_activity(owner, challenge_id, activity(" STRASSE "))
    draft = await service.edit_activity(owner, challenge_id, activity_id, ActivityField.TARGET, "1")
    assert draft.activities[0].target == 1
    draft = await service.remove_activity(owner, challenge_id, activity_id, draft.revision)
    assert draft.activities == ()
    await service.delete_draft(owner, challenge_id, draft.revision)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.NOT_FOUND):
        await service.get_challenge(owner, challenge_id)


@pytest.mark.asyncio
async def test_ownership_roles_and_manager_visibility(accounts: Accounts) -> None:
    service = accounts.service()
    draft = await service.create_draft(accounts.owner, "Owned draft")
    challenge_id = draft.summary.id
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await service.create_draft(accounts.visitor, "Denied draft")
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.NOT_FOUND):
        await service.get_challenge(accounts.other, challenge_id)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.NOT_FOUND):
        await service.set_field(accounts.other, challenge_id, ChallengeField.CAPACITY, "20")
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await service.list_challenges(accounts.other, all_owners=True, page=0)
    visible, _ = await service.list_challenges(accounts.other, all_owners=False, page=0)
    assert visible == []
    visible, _ = await service.list_challenges(accounts.manager, all_owners=True, page=0)
    assert challenge_id in {challenge.id for challenge in visible}
    await service.set_field(accounts.manager, challenge_id, ChallengeField.CAPACITY, "20")
    await accounts.users.apply_change(accounts.manager, accounts.owner, RoleAction.REVOKE)
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await service.set_field(accounts.owner, challenge_id, ChallengeField.CAPACITY, "25")
    manager_view = await service.get_challenge(accounts.manager, challenge_id)
    assert manager_view.capacity == 20


@pytest.mark.asyncio
async def test_publication_immutability_rotation_and_cancellation(accounts: Accounts) -> None:
    service, owner = accounts.service(), accounts.owner
    draft = await completed_draft(service, owner)
    challenge_id = draft.summary.id
    preview = await service.preview_action(owner, challenge_id, ChallengeAction.PUBLISH)
    draft = await service.set_field(
        owner, challenge_id, ChallengeField.DESCRIPTION, "Updated draft"
    )
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.STALE):
        await service.publish(owner, challenge_id, preview.revision)
    publication = await service.publish(owner, challenge_id, draft.revision)
    assert publication.challenge.summary.lifecycle is Lifecycle.REGISTRATION
    assert len(publication.access_code) == 12 and publication.access_code.isalnum()
    assert publication.access_code not in repr(publication)
    assert publication.challenge.code is not None
    activity_id = draft.activities[0].id
    for field, value in (
        (ChallengeField.TIMEZONE, "Europe/Paris"),
        (ChallengeField.START_DATE, "2030-01-04"),
        (ChallengeField.END_DATE, "2030-01-09"),
    ):
        with pytest.raises(ChallengeError, match=ChallengeErrorReason.DRAFT_ONLY):
            await service.set_field(owner, challenge_id, field, value)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.DRAFT_ONLY):
        await service.edit_activity(owner, challenge_id, activity_id, ActivityField.TARGET, "50")
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.CAPACITY_INCREASE_ONLY):
        await service.set_field(owner, challenge_id, ChallengeField.CAPACITY, "24")

    details = await service.set_field(owner, challenge_id, ChallengeField.CAPACITY, "30")
    assert details.capacity == 30
    rotated = await service.publish(owner, challenge_id, details.revision, rotate=True)
    assert rotated.access_code != publication.access_code
    assert rotated.challenge.code == publication.challenge.code
    async with accounts.sessions() as session:
        row = await session.get(Challenge, challenge_id)
        assert row is not None and row.password_version == 2 and row.password_hash is not None
        assert row.password_hash.startswith("$argon2id$")
        assert rotated.access_code not in row.password_hash
        assert PasswordHasher().verify(row.password_hash, rotated.access_code)

    accounts.now = datetime(2030, 1, 2, 19, tzinfo=UTC)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.REGISTRATION_ONLY):
        await service.publish(owner, challenge_id, rotated.challenge.revision, rotate=True)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.DRAFT_ONLY):
        await service.set_field(owner, challenge_id, ChallengeField.CAPACITY, "40")
    cancelled = await service.cancel(owner, challenge_id, rotated.challenge.revision)
    assert cancelled.summary.lifecycle is Lifecycle.CANCELLED
    assert cancelled.activities[0].id == activity_id


@pytest.mark.asyncio
async def test_publishing_boundary_and_completed_challenge(accounts: Accounts) -> None:
    service, owner = accounts.service(), accounts.owner
    draft = await completed_draft(service, owner)
    accounts.now = datetime(2030, 1, 2, 19, tzinfo=UTC)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.FUTURE_START):
        await service.publish(owner, draft.summary.id, draft.revision)
    accounts.now = datetime(2030, 1, 1, tzinfo=UTC)
    result = await service.publish(owner, draft.summary.id, draft.revision)
    accounts.now = datetime(2030, 1, 8, 19, tzinfo=UTC)
    with pytest.raises(ChallengeError, match=ChallengeErrorReason.CANNOT_CANCEL):
        await service.cancel(owner, draft.summary.id, result.challenge.revision)


@pytest.mark.asyncio
async def test_telegram_wizard_resumes_saved_draft_and_reveals_code_once(
    accounts: Accounts, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = TelegramUser(id=accounts.owner, is_bot=False, first_name="Owner")
    sent: list[TelegramMethod[object]] = []
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
    challenges = accounts.service()

    async with Bot("123456:fixture-token") as bot:

        async def request(_bot: Bot, method: TelegramMethod[object], **kwargs: object) -> object:
            if isinstance(method, GetMe):
                return TelegramUser(id=bot.id, is_bot=True, first_name="Bot", username="FixtureBot")
            sent.append(method)
            return True

        monkeypatch.setattr(bot.session, "make_request", request)

        async def send(value: str, *, callback: bool = False) -> None:
            message = Message(
                message_id=1,
                date=accounts.now,
                chat=Chat(id=owner.id, type="private"),
                from_user=owner,
                text=value if not callback else "Challenge screen",
            )
            if callback:
                query = CallbackQuery(
                    id="cb", from_user=owner, chat_instance="fixture", message=message, data=value
                )
                update = Update(update_id=1, callback_query=query)
            else:
                update = Update(update_id=1, message=message)
            await dispatcher.feed_update(bot, update, users=accounts.users, challenges=challenges)

        def data_for(label: str) -> str:
            message = sent[-1]
            assert isinstance(message, (EditMessageText, SendMessage))
            assert message.reply_markup is not None
            for row in message.reply_markup.inline_keyboard:
                for button in row:
                    if button.text.startswith(label) and button.callback_data:
                        assert len(button.callback_data.encode("utf-8")) <= 64
                        return button.callback_data
            raise AssertionError(f"No button for {label!r}")

        async def press(label: str) -> None:
            await send(data_for(label), callback=True)

        await send(MenuCallback(action=MenuAction.CREATE_CHALLENGE).pack(), callback=True)
        await send("Reading Club")
        await press(strings.SKIP)
        await send("2030-01-03")
        await send("2030-01-08")
        await press("Use Asia/Almaty")
        await send("25")
        await send("Read")
        await press(strings.SKIP)
        await send("pages")
        await press("Daily")
        await send("100")
        await send("25, 50, 100")

        dispatcher = Dispatcher()
        dispatcher.include_router(create_router())
        challenges = accounts.service()
        await send(MenuCallback(action=MenuAction.MANAGE_CHALLENGES).pack(), callback=True)
        await press("Reading Club")
        review = sent[-1]
        assert isinstance(review, EditMessageText)
        assert "Read\n\n- Daily pages\n- Goal 100" in review.text and "Capacity: 25" in review.text
        await press(strings.ADD_ACTIVITY)
        await send("Journal")
        await press(strings.SKIP)
        await send("entries")
        await press("Weekly")
        await send("1")
        await send("1")
        await press(strings.PUBLISH)
        confirm_data = data_for(texts.CONFIRM)
        await send(confirm_data, callback=True)
        receipt = sent[-1]
        assert isinstance(receipt, EditMessageText)
        assert (
            "https://t.me/FixtureBot?start=join_" in receipt.text and "Access code:" in receipt.text
        )
        await press(strings.BACK_TO_CHALLENGE)
        review = sent[-1]
        assert isinstance(review, EditMessageText)
        assert "Journal\n\n- Weekly entries\n- Goal 1" in review.text
        assert "Access code:" not in review.text
        await send(confirm_data, callback=True)
        answer = sent[-1]
        assert isinstance(answer, AnswerCallbackQuery) and answer.text == texts.EXPIRED_CONFIRMATION
        await dispatcher.storage.close()
