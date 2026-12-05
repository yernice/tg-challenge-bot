import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import randbelow

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage
from aiogram.methods.base import TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from challenge_bot.bot import enrollment_texts as strings
from challenge_bot.bot import texts
from challenge_bot.bot.callbacks import MenuAction, MenuCallback, RosterPage
from challenge_bot.bot.routers import create_router
from challenge_bot.db.models import AccessAttempt, Activity, AuditEvent, Challenge, Membership, User
from challenge_bot.domain.challenges import ActivityField, ChallengeField, Publication
from challenge_bot.domain.memberships import (
    EnrollmentError,
    EnrollmentErrorReason,
    MembershipInfo,
    MembershipStatus,
    MembershipTab,
)
from challenge_bot.domain.users import RoleAction, UserError, UserErrorReason
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import AccessTicket, MembershipService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.users import UserService


@dataclass(slots=True)
class Scenario:
    sessions: async_sessionmaker[AsyncSession]
    users: UserService
    owner: int
    alice: int
    bob: int
    manager: int
    other: int
    now: datetime = datetime(2030, 1, 1, tzinfo=UTC)

    def enrollment(self) -> MembershipService:
        return MembershipService(self.sessions, self.users, clock=lambda: self.now)

    def challenges(self) -> ChallengeService:
        return ChallengeService(self.sessions, self.users, "Asia/Almaty", clock=lambda: self.now)

    async def publish(self, name: str = "Reading circle", capacity: int = 2) -> Publication:
        service = self.challenges()
        draft = await service.create_draft(self.owner, name)
        challenge = draft.summary.id
        await service.set_dates(self.owner, challenge, "2030-01-03", "2030-01-05")
        await service.set_field(self.owner, challenge, ChallengeField.CAPACITY, str(capacity))
        draft = await service.add_activity(
            self.owner,
            challenge,
            {
                ActivityField.NAME: "Read",
                ActivityField.DESCRIPTION: "",
                ActivityField.UNIT: "pages",
                ActivityField.FREQUENCY: "daily",
                ActivityField.TARGET: "100",
                ActivityField.QUICK_AMOUNTS: "25, 50, 100",
            },
        )
        return await service.publish(self.owner, challenge, draft.revision)


@pytest_asyncio.fixture
async def scenario(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[Scenario]:
    base = 2**51 + randbelow(2**49)
    owner, alice, bob, manager, other = range(base, base + 5)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({manager}))
    try:
        for actor, name in zip(
            range(base, base + 5), ("Owner", "Alice", "Bob", "Manager", "Other"), strict=True
        ):
            await users.register(telegram_id=actor, username=None, display_name=name)
        await users.apply_change(manager, owner, RoleAction.GRANT)
        await users.apply_change(manager, other, RoleAction.GRANT)
        yield Scenario(sessions, users, owner, alice, bob, manager, other)
    finally:
        async with sessions.begin() as session:
            user_ids = select(User.id).where(User.telegram_id.between(base, base + 4))
            challenge_ids = select(Challenge.id).where(Challenge.owner_id.in_(user_ids))
            await session.execute(
                delete(AccessAttempt).where(AccessAttempt.challenge_id.in_(challenge_ids))
            )
            await session.execute(
                delete(Membership).where(Membership.challenge_id.in_(challenge_ids))
            )
            await session.execute(delete(Activity).where(Activity.challenge_id.in_(challenge_ids)))
            await session.execute(delete(Challenge).where(Challenge.owner_id.in_(user_ids)))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.telegram_id.between(base, base + 4)))


@pytest.mark.asyncio
async def test_search_paginates_filters_and_computes_full_flag(scenario: Scenario) -> None:
    service = scenario.enrollment()
    publication = await scenario.publish("Reading % Circle", capacity=1)
    original_id = publication.challenge.summary.id
    code = publication.challenge.code
    assert code is not None
    await service.join(scenario.owner, original_id, publication.access_code)
    await scenario.challenges().create_draft(scenario.owner, "Reading draft")

    async with scenario.sessions.begin() as session:
        original = await session.get(Challenge, original_id)
        assert original is not None
        for index in range(11):
            session.add(
                Challenge(
                    owner_id=original.owner_id,
                    code=f"z{index}",
                    name=f"Reading {index}",
                    status=original.status,
                    start_date=original.start_date,
                    end_date=original.end_date,
                    timezone=original.timezone,
                    capacity=1,
                    password_version=1,
                    password_hash=original.password_hash,
                    published_at=original.published_at,
                )
            )

    first, has_next = await service.search(scenario.alice, "rEaDiNg", 0)
    second, last_has_next = await service.search(scenario.alice, "rEaDiNg", 1)
    assert len(first) == 10 and has_next
    assert len(second) == 2 and not last_has_next
    assert {result.challenge.id for result in first}.isdisjoint(
        result.challenge.id for result in second
    )
    exact, _ = await service.search(scenario.alice, code.upper(), 0)
    assert len(exact) == 1 and exact[0].full
    literal, _ = await service.search(scenario.alice, "%", 0)
    assert [result.code for result in literal] == [code]
    view = await service.details(scenario.alice, code=code)
    assert view.membership is None and view.joined_count == 1

    scenario.now = datetime(2030, 1, 2, 19, tzinfo=UTC)
    assert await service.search(scenario.alice, "reading", 0) == ([], False)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.NOT_FOUND):
        await service.details(scenario.alice, code=code)
    active, _ = await service.my_challenges(scenario.owner, MembershipTab.ACTIVE, 0)
    assert [item.id for item in active] == [original_id]


@pytest.mark.asyncio
async def test_join_is_idempotent_and_no_plaintext_is_persisted(scenario: Scenario) -> None:
    publication = await scenario.publish()
    challenge = publication.challenge.summary.id
    service = scenario.enrollment()
    wrong = "BadCode12345"
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
        await service.join(scenario.alice, challenge, wrong)
    member = await service.join(scenario.alice, challenge, publication.access_code)
    assert member.status == MembershipStatus.JOINED
    restarted_service = scenario.enrollment()
    assert (
        await restarted_service.join(scenario.alice, challenge, publication.access_code) == member
    )
    joined, _ = await restarted_service.my_challenges(scenario.alice, MembershipTab.UPCOMING, 0)
    assert [item.id for item in joined] == [challenge]
    async with scenario.sessions() as session:
        attempts = (
            await session.scalars(
                select(AccessAttempt)
                .where(AccessAttempt.challenge_id == challenge)
                .order_by(AccessAttempt.id)
            )
        ).all()
        rows = (
            await session.scalars(select(Membership).where(Membership.challenge_id == challenge))
        ).all()
        stored = await session.get(Challenge, challenge)
        assert [attempt.accepted for attempt in attempts] == [False, True]
        assert len(rows) == 1 and rows[0].id == member.id
        assert stored and stored.password_hash and stored.password_hash.startswith("$argon2id$")
        for row in [stored, *attempts, *rows]:
            values = tuple(vars(row).values())
            assert publication.access_code not in values and wrong not in values


@pytest.mark.asyncio
async def test_two_verifications_racing_for_final_seat(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await scenario.publish(capacity=1)
    challenge = result.challenge.summary.id
    service = scenario.enrollment()
    matches = service._matches
    arrived = 0
    both_reserved = asyncio.Event()

    async def wait_for_both(ticket: AccessTicket, code: str) -> bool:
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both_reserved.set()
        async with asyncio.timeout(10):
            await both_reserved.wait()
        return await matches(ticket, code)

    monkeypatch.setattr(service, "_matches", wait_for_both)
    outcomes = await asyncio.gather(
        service.join(scenario.alice, challenge, result.access_code),
        service.join(scenario.bob, challenge, result.access_code),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, MembershipInfo) for outcome in outcomes) == 1
    assert [e.reason for e in outcomes if isinstance(e, EnrollmentError)] == [
        EnrollmentErrorReason.FULL
    ]
    assert (await service.details(scenario.owner, challenge_id=challenge)).joined_count == 1


@pytest.mark.asyncio
async def test_rotation_during_verification_and_stale_prompt(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    publication = await scenario.publish()
    challenge = publication.challenge.summary.id
    service = scenario.enrollment()
    old_version = await service.join_offer(scenario.alice, challenge)
    matches = service._matches
    rotated: Publication | None = None

    async def rotate_after_hash(ticket: AccessTicket, code: str) -> bool:
        nonlocal rotated
        matched = await matches(ticket, code)
        rotated = await scenario.challenges().publish(
            scenario.owner, challenge, publication.challenge.revision, rotate=True
        )
        return matched

    monkeypatch.setattr(service, "_matches", rotate_after_hash)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
        await service.join(scenario.alice, challenge, publication.access_code, version=old_version)
    assert rotated is not None
    service = scenario.enrollment()
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
        await service.join(scenario.alice, challenge, rotated.access_code, version=old_version)
    await service.join(scenario.alice, challenge, rotated.access_code)


@pytest.mark.asyncio
async def test_in_flight_duplicate_returns_existing_membership_after_rotation(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    publication = await scenario.publish(capacity=1)
    challenge = publication.challenge.summary.id
    service = scenario.enrollment()
    matches = service._matches
    joined: MembershipInfo | None = None

    async def join_and_rotate(ticket: AccessTicket, code: str) -> bool:
        nonlocal joined
        matched = await matches(ticket, code)
        joined = await scenario.enrollment().join(
            scenario.alice, challenge, publication.access_code
        )
        await scenario.challenges().publish(
            scenario.owner, challenge, publication.challenge.revision, rotate=True
        )
        return matched

    monkeypatch.setattr(service, "_matches", join_and_rotate)
    result = await service.join(scenario.alice, challenge, publication.access_code)
    assert result == joined
    assert (await service.details(scenario.alice, challenge_id=challenge)).joined_count == 1


@pytest.mark.asyncio
async def test_limits_persist_across_sessions_and_expired_records_are_pruned(
    scenario: Scenario,
) -> None:
    published = [await scenario.publish(f"Challenge {index}") for index in range(4)]
    service = scenario.enrollment()
    for record in published[:3]:
        challenge_id = record.challenge.summary.id
        for _ in range(5):
            with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
                await service.join(scenario.alice, challenge_id, "wrong")
        with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
            await scenario.enrollment().join(scenario.alice, challenge_id, record.access_code)
    last = published[3]
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CODE):
        await scenario.enrollment().join(
            scenario.alice, last.challenge.summary.id, last.access_code
        )
    scenario.now += timedelta(minutes=15)
    await scenario.enrollment().join(scenario.alice, last.challenge.summary.id, last.access_code)
    async with scenario.sessions() as session:
        attempts = (await session.scalars(select(AccessAttempt))).all()
        assert len(attempts) == 1 and attempts[0].accepted


@pytest.mark.asyncio
async def test_withdraw_rejoin_and_owner_removal_authorization(scenario: Scenario) -> None:
    publication = await scenario.publish()
    challenge = publication.challenge.summary.id
    service = scenario.enrollment()
    before = await service.join(scenario.alice, challenge, publication.access_code)
    scenario.now += timedelta(minutes=1)
    left = await service.withdraw(scenario.alice, challenge, before.id, before.revision)
    assert left.status == MembershipStatus.WITHDRAWN and left.ended_at == scenario.now
    after = await service.join(scenario.alice, challenge, publication.access_code)
    assert after.id == before.id and after.joined_at == scenario.now and after.ended_at is None
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.STALE):
        await service.remove(scenario.owner, challenge, before.id, before.revision)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.NOT_FOUND):
        await service.remove(scenario.other, challenge, after.id, after.revision)
    with pytest.raises(UserError, match=UserErrorReason.PERMISSION_DENIED):
        await service.roster(scenario.alice, challenge, 0)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.NOT_FOUND):
        await service.withdraw(scenario.bob, challenge, after.id, after.revision)
    _, listing, _ = await service.roster(scenario.owner, challenge, 0)
    assert [entry.telegram_id for entry in listing] == [scenario.alice]
    removed = await service.remove(
        scenario.manager, challenge, after.id, after.revision, "Test reason"
    )
    assert removed.id == before.id and removed.status == MembershipStatus.REMOVED
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.REMOVED):
        await service.join(scenario.alice, challenge, publication.access_code)
    async with scenario.sessions() as session:
        row = await session.get(Membership, before.id)
        assert row is not None and row.removal_reason == "Test reason"


@pytest.mark.asyncio
async def test_suspended_full_started_cancelled_and_completed(scenario: Scenario) -> None:
    result = await scenario.publish(capacity=1)
    cancelled = await scenario.publish("Cancelled challenge")
    challenge = result.challenge.summary.id
    service = scenario.enrollment()
    member = await service.join(scenario.alice, challenge, result.access_code)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.FULL):
        await service.join(scenario.bob, challenge, result.access_code)
    await scenario.users.apply_change(scenario.manager, scenario.alice, RoleAction.SUSPEND)
    with pytest.raises(UserError, match=UserErrorReason.SUSPENDED):
        await service.withdraw(scenario.alice, challenge, member.id, member.revision)
    await scenario.users.apply_change(scenario.manager, scenario.alice, RoleAction.UNSUSPEND)
    await scenario.challenges().cancel(
        scenario.owner, cancelled.challenge.summary.id, cancelled.challenge.revision
    )
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CLOSED):
        await service.join(scenario.bob, cancelled.challenge.summary.id, cancelled.access_code)
    scenario.now = datetime(2030, 1, 3, tzinfo=UTC)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.CLOSED):
        await service.join(scenario.bob, challenge, result.access_code)
    scenario.now = datetime(2030, 1, 6, tzinfo=UTC)
    with pytest.raises(EnrollmentError, match=EnrollmentErrorReason.READ_ONLY):
        await service.withdraw(scenario.alice, challenge, member.id, member.revision)
    completed, _ = await service.my_challenges(scenario.alice, MembershipTab.COMPLETED, 0)
    assert [item.id for item in completed] == [challenge]


@pytest.mark.asyncio
async def test_invite_privacy_code_deletion_and_owner_confirmation(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    publication = await scenario.publish()
    challenge = publication.challenge.summary.id
    service = scenario.enrollment()
    sent: list[TelegramMethod[object]] = []
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())

    async with Bot("123456:fixture-token") as bot:

        async def request(_bot: Bot, method: TelegramMethod[object], **kwargs: object) -> object:
            sent.append(method)
            if isinstance(method, DeleteMessage):
                raise TelegramBadRequest(method=method, message="Delete unavailable")
            return True

        async def send(
            actor: int, value: str, *, callback: bool = False, group: bool = False
        ) -> None:
            user = TelegramUser(
                id=actor, is_bot=False, first_name="Alice" if actor == scenario.alice else "Owner"
            )
            message = Message(
                message_id=1,
                date=scenario.now,
                chat=Chat(id=-10 if group else actor, type="group" if group else "private"),
                from_user=user,
                text=value if not callback else "Enrollment screen",
            )
            if callback:
                query = CallbackQuery(
                    id="fixture",
                    from_user=user,
                    chat_instance="fixture",
                    message=message,
                    data=value,
                )
                update = Update(update_id=1, callback_query=query)
            else:
                update = Update(update_id=1, message=message)
            await dispatcher.feed_update(
                bot,
                update,
                users=scenario.users,
                memberships=service,
                progress=ProgressService(
                    scenario.sessions, scenario.users, clock=lambda: scenario.now
                ),
            )

        def data_for(label: str) -> str:
            panel = sent[-1]
            assert isinstance(panel, (SendMessage, EditMessageText)) and panel.reply_markup
            for row in panel.reply_markup.inline_keyboard:
                for button in row:
                    if button.text.startswith(label) and button.callback_data:
                        assert len(button.callback_data.encode("utf-8")) <= 64
                        assert publication.access_code not in button.callback_data
                        return button.callback_data
            raise AssertionError(f"No button for {label!r}")

        monkeypatch.setattr(bot.session, "make_request", request)
        await send(scenario.alice, f"/start join_{publication.challenge.code}")
        assert isinstance(sent[-1], SendMessage) and "individual progress" in sent[-1].text
        join = data_for(strings.JOIN)
        count = len(sent)
        await send(scenario.alice, publication.access_code)
        assert len(sent) == count
        assert (await service.details(scenario.alice, challenge_id=challenge)).membership is None

        await send(scenario.alice, join, callback=True)
        acknowledge = data_for(strings.ACKNOWLEDGE)
        await send(scenario.alice, "/cancel")
        await send(scenario.alice, acknowledge, callback=True)
        assert isinstance(sent[-1], AnswerCallbackQuery) and sent[-1].text == strings.STALE
        await send(scenario.alice, join, callback=True)
        await send(scenario.alice, data_for(strings.ACKNOWLEDGE), callback=True)
        count = len(sent)
        await send(scenario.alice, publication.access_code, group=True)
        assert len(sent) == count
        await send(scenario.alice, publication.access_code)
        assert isinstance(sent[-2], DeleteMessage)
        assert isinstance(sent[-1], SendMessage) and strings.JOINED in sent[-1].text
        assert all(publication.access_code not in str(method) for method in sent)

        await send(
            scenario.alice, MenuCallback(action=MenuAction.MY_CHALLENGES).pack(), callback=True
        )
        assert data_for("Reading circle")
        await send(scenario.owner, RosterPage(challenge_id=challenge).pack(), callback=True)
        await send(scenario.owner, data_for(strings.REMOVE), callback=True)
        await send(scenario.owner, "Optional reason")
        confirm = data_for(texts.CONFIRM)
        view = await service.details(scenario.alice, challenge_id=challenge)
        assert view.membership and view.membership.status == MembershipStatus.JOINED
        await send(scenario.owner, confirm, callback=True)
        view = await service.details(scenario.alice, challenge_id=challenge)
        assert view.membership and view.membership.status == MembershipStatus.REMOVED
        await dispatcher.storage.close()
