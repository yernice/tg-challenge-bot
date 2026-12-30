import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from secrets import randbelow

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from challenge_bot.bot import progress_texts
from challenge_bot.bot.callbacks import MenuAction, MenuCallback
from challenge_bot.bot.routers import create_router
from challenge_bot.db.models import (
    AccessAttempt,
    Activity,
    AuditEvent,
    Challenge,
    Membership,
    ProgressEntry,
    User,
)
from challenge_bot.domain.challenges import ActivityField, ChallengeField
from challenge_bot.domain.memberships import MembershipInfo
from challenge_bot.domain.progress import ProgressError, ProgressErrorReason
from challenge_bot.domain.stats import PersonalTotal, StatsAudience
from challenge_bot.domain.users import RoleAction, UserError, UserErrorReason
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService

PRESTART = datetime(2030, 1, 1, tzinfo=UTC)
START = date(2030, 1, 3)
END = date(2030, 1, 8)


@dataclass(frozen=True, slots=True)
class Training:
    id: int
    daily: int
    weekly: int
    membership: MembershipInfo


@dataclass(slots=True)
class Scenario:
    sessions: async_sessionmaker[AsyncSession]
    users: UserService
    actor: int
    other: int
    now: datetime = datetime(2030, 1, 3, 12, tzinfo=UTC)

    def progress(self) -> ProgressService:
        return ProgressService(self.sessions, self.users, clock=lambda: self.now)

    def memberships(self) -> MembershipService:
        return MembershipService(self.sessions, self.users, clock=lambda: self.now)

    async def seed(
        self, name: str = "Training", *, daily_goal: int = 100, end: date = END
    ) -> Training:
        challenges = ChallengeService(
            self.sessions, self.users, "Asia/Almaty", clock=lambda: PRESTART
        )
        draft = await challenges.create_draft(self.actor, name)
        challenge_id = draft.summary.id
        await challenges.set_dates(self.actor, challenge_id, START.isoformat(), end.isoformat())
        await challenges.set_field(self.actor, challenge_id, ChallengeField.CAPACITY, "5")
        for activity, frequency, target, presets in (
            ("Read", "DAILY", str(daily_goal), "33, 100"),
            ("Journal", "WEEKLY", "1", "1"),
        ):
            draft = await challenges.add_activity(
                self.actor,
                challenge_id,
                {
                    ActivityField.NAME: activity,
                    ActivityField.DESCRIPTION: "",
                    ActivityField.UNIT: "pages",
                    ActivityField.FREQUENCY: frequency,
                    ActivityField.TARGET: target,
                    ActivityField.QUICK_AMOUNTS: presets,
                },
            )
        published = await challenges.publish(self.actor, challenge_id, draft.revision)
        memberships = MembershipService(self.sessions, self.users, clock=lambda: PRESTART)
        member = await memberships.join(self.actor, challenge_id, published.access_code)
        await memberships.join(self.other, challenge_id, published.access_code)
        daily, weekly = published.challenge.activities
        return Training(challenge_id, daily.id, weekly.id, member)


@pytest_asyncio.fixture
async def scenario(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[Scenario]:
    actor = 2**51 + randbelow(2**49)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({actor}))
    try:
        await users.register(telegram_id=actor, username=None, display_name="Reader")
        await users.register(telegram_id=actor + 1, username=None, display_name="Other reader")
        yield Scenario(sessions, users, actor, actor + 1)
    finally:
        async with sessions.begin() as session:
            owners = select(User.id).where(User.telegram_id.between(actor, actor + 1))
            challenges = select(Challenge.id).where(Challenge.owner_id.in_(owners))
            memberships = select(Membership.id).where(Membership.challenge_id.in_(challenges))
            await session.execute(
                delete(ProgressEntry).where(ProgressEntry.membership_id.in_(memberships))
            )
            await session.execute(delete(Membership).where(Membership.challenge_id.in_(challenges)))
            await session.execute(
                delete(AccessAttempt).where(AccessAttempt.challenge_id.in_(challenges))
            )
            await session.execute(delete(Activity).where(Activity.challenge_id.in_(challenges)))
            await session.execute(delete(Challenge).where(Challenge.owner_id.in_(owners)))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(owners)))
            await session.execute(delete(User).where(User.telegram_id.between(actor, actor + 1)))


@pytest.mark.asyncio
async def test_presets_accumulate_and_custom_amount_can_exceed_goal(scenario: Scenario) -> None:
    training = await scenario.seed()
    service = scenario.progress()
    args = scenario.actor, training.id, training.daily
    first = await service.record(*args, 33, START, "callback:first", preset=True)
    second = await service.record(*args, 33, START, "callback:second", preset=True)
    assert first.entry.id != second.entry.id and second.progress.total == 66
    duplicate = await service.record(*args, 33, START, "callback:first", preset=True)
    assert not duplicate.changed and duplicate.entry.id == first.entry.id
    assert duplicate.progress.total == 66
    with pytest.raises(ProgressError, match=ProgressErrorReason.INVALID_PRESET):
        await service.record(*args, 42, START, "callback:forged", preset=True)
    last = await service.record(*args, 34, START, "callback:remaining", preset=True)
    assert last.progress.total == 100 and last.progress.remaining == 0
    custom = await service.record(*args, 23, START, "message:1:1")
    assert custom.progress.total == 123 and custom.progress.remaining == 0
    for invalid in (0, -1, 1_000_001):
        with pytest.raises(ProgressError, match=ProgressErrorReason.INVALID_AMOUNT):
            await service.record(*args, invalid, START, "message:invalid")
    dashboard = await scenario.progress().dashboard(scenario.actor, training.id)
    assert [view.total for view in dashboard.activities] == [123, 0]


@pytest.mark.asyncio
async def test_concurrent_inputs_and_conditional_undo_have_exact_totals(scenario: Scenario) -> None:
    training = await scenario.seed()
    service = scenario.progress()
    args = scenario.actor, training.id, training.daily
    a, duplicate, b = await asyncio.gather(
        service.record(*args, 33, START, "callback:abc", preset=True),
        service.record(*args, 33, START, "callback:abc", preset=True),
        service.record(*args, 33, START, "callback:xyz", preset=True),
    )
    assert a.entry.id == duplicate.entry.id != b.entry.id
    assert sum(result.changed for result in (a, duplicate, b)) == 2
    with pytest.raises(ProgressError, match=ProgressErrorReason.UNAVAILABLE):
        await service.undo(scenario.other, training.id, a.entry.id)

    _, undo, repeated = await asyncio.gather(
        service.record(*args, 100, START, "callback:extra", preset=True),
        service.undo(scenario.actor, training.id, a.entry.id),
        service.undo(scenario.actor, training.id, a.entry.id),
    )
    assert sum(result.changed for result in (undo, repeated)) == 1
    assert undo.entry.undone_at is not None and repeated.entry.undone_at is not None
    event = await service.record(*args, 33, START, "callback:abc", preset=True)
    assert not event.changed and event.progress.total == 133
    _, entries = await service.recent(scenario.actor, training.id)
    assert [item.entry.amount for item in entries] == [100, 33]
    async with scenario.sessions() as session:
        stored = await session.get(ProgressEntry, a.entry.id)
        assert stored is not None and stored.amount == 33 and stored.undone_at is not None


@pytest.mark.asyncio
async def test_cross_challenge_inactive_suspended_and_withdrawn_are_rejected(
    scenario: Scenario,
) -> None:
    training = await scenario.seed()
    another = await scenario.seed("Another training")
    service = scenario.progress()
    assert await service.single_active(scenario.actor) is None
    with pytest.raises(ProgressError, match=ProgressErrorReason.UNAVAILABLE):
        await service.record(
            scenario.actor, training.id, another.daily, 33, START, "wrong-activity"
        )
    scenario.now = PRESTART
    with pytest.raises(ProgressError, match=ProgressErrorReason.INACTIVE):
        await service.record(scenario.actor, training.id, training.daily, 33, START, "early")
    scenario.now = datetime(2030, 1, 4, 12, tzinfo=UTC)
    await scenario.users.apply_change(scenario.actor, scenario.other, RoleAction.SUSPEND)
    with pytest.raises(UserError, match=UserErrorReason.SUSPENDED):
        await service.dashboard(scenario.other, training.id)
    posted = await service.record(
        scenario.actor, training.id, training.daily, 33, date(2030, 1, 4), "before-withdraw"
    )
    await scenario.memberships().withdraw(
        scenario.actor, training.id, training.membership.id, training.membership.revision
    )
    assert await service.single_active(scenario.actor) == another.id
    with pytest.raises(ProgressError, match=ProgressErrorReason.NOT_JOINED):
        await service.record(
            scenario.actor, training.id, training.daily, 33, date(2030, 1, 4), "after"
        )
    with pytest.raises(ProgressError, match=ProgressErrorReason.NOT_JOINED):
        await service.undo(scenario.actor, training.id, posted.entry.id)
    scenario.now = datetime(2030, 1, 9, tzinfo=UTC)
    with pytest.raises(ProgressError, match=ProgressErrorReason.INACTIVE):
        await service.dashboard(scenario.actor, another.id)


@pytest.mark.asyncio
async def test_stale_daily_and_weekly_callbacks_use_local_periods(scenario: Scenario) -> None:
    training = await scenario.seed()
    service = scenario.progress()
    actor, challenge = scenario.actor, training.id
    scenario.now = datetime(2030, 1, 3, 18, 59, tzinfo=UTC)
    first = await service.record(actor, challenge, training.daily, 33, START, "daily-before")
    assert first.entry.recorded_at == scenario.now
    scenario.now += timedelta(minutes=1)
    with pytest.raises(ProgressError, match=ProgressErrorReason.STALE):
        await service.record(actor, challenge, training.daily, 33, START, "previous-day")
    with pytest.raises(ProgressError, match=ProgressErrorReason.STALE):
        await service.undo(actor, challenge, first.entry.id)
    _, recent = await service.recent(actor, challenge)
    assert recent == []
    scenario.now = datetime(2030, 1, 6, 18, 59, tzinfo=UTC)
    week = await service.record(actor, challenge, training.weekly, 1, START, "weekly-before")
    scenario.now += timedelta(minutes=1)
    with pytest.raises(ProgressError, match=ProgressErrorReason.STALE):
        await service.record(actor, challenge, training.weekly, 1, START, "previous-week")
    with pytest.raises(ProgressError, match=ProgressErrorReason.STALE):
        await service.undo(actor, challenge, week.entry.id)
    monday = date(2030, 1, 7)
    current = await service.record(actor, challenge, training.weekly, 1, monday, "current-week")
    assert current.progress.total == 2 and current.progress.period.end_exclusive == END + timedelta(
        days=1
    )


@pytest.mark.asyncio
async def test_existing_daily_entries_count_toward_the_same_goal_after_midnight(
    scenario: Scenario,
) -> None:
    training = await scenario.seed(daily_goal=70, end=START + timedelta(days=6))
    service = scenario.progress()
    actor, challenge = scenario.actor, training.id
    args = (actor, challenge, training.daily)
    await service.record(*args, 12, START, "day-one")
    scenario.now += timedelta(days=1)
    tomorrow = START + timedelta(days=1)

    view = await service.activity(*args, tomorrow)
    assert progress_texts.progress_label(view) == "12/70"
    assert view.remaining == 58
    assert (await service.dashboard(actor, challenge)).activities[0].total == 12
    report = await StatsService(
        scenario.sessions, scenario.users, clock=lambda: scenario.now
    ).report(actor, challenge, StatsAudience.PERSONAL)
    assert report.activities[0].challenge_total == PersonalTotal(12, 70)
    assert report.activities[0].current == PersonalTotal(0, 10)

    entry = await service.record(*args, 8, tomorrow, "day-two")
    assert progress_texts.progress_label(entry.progress) == "20/70"
    undone = await service.undo(actor, challenge, entry.entry.id)
    assert progress_texts.progress_label(undone.progress) == "12/70"


@pytest.mark.asyncio
async def test_rate_limit_spans_challenges_and_recent_entries_are_capped(
    scenario: Scenario,
) -> None:
    training = await scenario.seed()
    other = await scenario.seed("Other training")
    service = scenario.progress()
    for i in range(9):
        await service.record(scenario.actor, training.id, training.daily, 1, START, f"event:{i}")
    await service.record(scenario.actor, other.id, other.daily, 1, START, "other")
    with pytest.raises(ProgressError, match=ProgressErrorReason.RATE_LIMITED):
        await service.record(scenario.actor, training.id, training.daily, 1, START, "rate-limited")
    replay = await service.record(scenario.actor, training.id, training.daily, 1, START, "event:0")
    assert not replay.changed
    scenario.now += timedelta(seconds=6)
    for i in (1, 2):
        await service.record(scenario.actor, training.id, training.daily, 1, START, f"later:{i}")
    _, recent = await service.recent(scenario.actor, training.id)
    assert len(recent) == 10
    assert recent[0].entry.recorded_at == scenario.now
    assert replay.entry.id not in {item.entry.id for item in recent}


@pytest.mark.asyncio
async def test_telegram_two_tap_custom_recent_and_refresh(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    training = await scenario.seed()
    sent: list[TelegramMethod[object]] = []
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
    actor = TelegramUser(id=scenario.actor, is_bot=False, first_name="Reader")
    progress = scenario.progress()
    memberships = scenario.memberships()
    update_id = 0

    async with Bot("123456:fixture-token") as bot:

        async def request(_bot: Bot, method: TelegramMethod[object], **kwargs: object) -> object:
            sent.append(method)
            return True

        async def send(value: str, *, query_id: str | None = None) -> None:
            nonlocal update_id
            update_id += 1
            message = Message(
                message_id=update_id,
                date=PRESTART,
                chat=Chat(id=actor.id, type="private"),
                from_user=actor,
                text="Progress panel" if query_id else value,
            )
            if query_id:
                query = CallbackQuery(
                    id=query_id,
                    from_user=actor,
                    chat_instance="progress",
                    message=message,
                    data=value,
                )
                update = Update(update_id=update_id, callback_query=query)
            else:
                update = Update(update_id=update_id, message=message)
            await dispatcher.feed_update(
                bot, update, users=scenario.users, progress=progress, memberships=memberships
            )

        def button(label: str) -> str:
            panel = sent[-1]
            assert isinstance(panel, (EditMessageText, SendMessage)) and panel.reply_markup
            for row in panel.reply_markup.inline_keyboard:
                for item in row:
                    if item.text.startswith(label) and item.callback_data:
                        return item.callback_data
            raise AssertionError(f"Missing button {label!r}")

        async def press(label: str) -> None:
            await send(button(label), query_id=f"query:{update_id}")

        monkeypatch.setattr(bot.session, "make_request", request)
        await send(MenuCallback(action=MenuAction.MY_CHALLENGES).pack(), query_id="menu")
        assert isinstance(sent[-1], EditMessageText) and "Read · 0/100" in sent[-1].text
        await press("Read")
        preset = button("+33")
        await send(preset, query_id="same-delivery")
        assert isinstance(sent[-1], EditMessageText) and "Saved +33" in sent[-1].text
        await send(preset, query_id="same-delivery")
        assert isinstance(sent[-1], EditMessageText) and "33/100" in sent[-1].text
        await press(progress_texts.ADD_MORE)
        await press(progress_texts.CUSTOM)
        await send("5.5")
        assert isinstance(sent[-1], SendMessage) and sent[-1].text == progress_texts.CUSTOM_PROMPT
        await send("67")
        assert isinstance(sent[-1], SendMessage) and "100/100" in sent[-1].text
        await press(progress_texts.ACTIVITIES)
        await press(progress_texts.RECENT)
        await press("Undo +33")
        assert isinstance(sent[-1], EditMessageText) and "67/100" in sent[-1].text
        await press(progress_texts.ADD_MORE)
        old_button = button("+33")
        scenario.now += timedelta(days=1)
        await send(old_button, query_id="yesterday")
        assert isinstance(sent[-2], AnswerCallbackQuery)
        assert (
            isinstance(sent[-1], EditMessageText) and progress_texts.STALE_SCREEN in sent[-1].text
        )
        assert "Read · 67/100" in sent[-1].text
    dashboard = await scenario.progress().dashboard(scenario.actor, training.id)
    assert dashboard.activities[0].total == 67
