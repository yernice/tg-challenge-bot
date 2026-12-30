from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from secrets import randbelow

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery, EditMessageText, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from challenge_bot.bot import stats_texts
from challenge_bot.bot.callbacks import StatsHistory, StatsPanel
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
from challenge_bot.domain.progress import ProgressChange
from challenge_bot.domain.stats import (
    Completion,
    PeriodStatus,
    PersonalTotal,
    ReportScope,
    StatsAudience,
    StatsError,
    TeamTotal,
)
from challenge_bot.domain.users import RoleAction, UserError
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService

PRESTART = datetime(2030, 1, 29, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Published:
    id: int
    daily: int
    weekly: int
    members: dict[int, MembershipInfo]


@dataclass(slots=True)
class Scenario:
    sessions: async_sessionmaker[AsyncSession]
    users: UserService
    owner: int
    manager: int
    alice: int
    bob: int
    cara: int
    outsider: int
    now: datetime = datetime(2030, 1, 30, 10, tzinfo=UTC)
    event: int = 0

    def stats(self) -> StatsService:
        return StatsService(self.sessions, self.users, clock=lambda: self.now)

    def service(self) -> ProgressService:
        return ProgressService(self.sessions, self.users, clock=lambda: self.now)

    async def seed(self, *participants: int, end: date = date(2030, 2, 6)) -> Published:
        challenges = ChallengeService(
            self.sessions, self.users, "Asia/Almaty", clock=lambda: PRESTART
        )
        draft = await challenges.create_draft(self.owner, "Reading challenge")
        challenge_id = draft.summary.id
        await challenges.set_dates(self.owner, challenge_id, "2030-01-30", end.isoformat())
        await challenges.set_field(self.owner, challenge_id, ChallengeField.CAPACITY, "10")
        for name, frequency, target in (("Read", "DAILY", "100"), ("Journal", "WEEKLY", "1")):
            draft = await challenges.add_activity(
                self.owner,
                challenge_id,
                {
                    ActivityField.NAME: name,
                    ActivityField.DESCRIPTION: "",
                    ActivityField.UNIT: "pages",
                    ActivityField.FREQUENCY: frequency,
                    ActivityField.TARGET: target,
                    ActivityField.QUICK_AMOUNTS: target,
                },
            )
        publication = await challenges.publish(self.owner, challenge_id, draft.revision)
        memberships = MembershipService(self.sessions, self.users, clock=lambda: PRESTART)
        members = {
            user: await memberships.join(user, challenge_id, publication.access_code)
            for user in participants
        }
        daily, weekly = publication.challenge.activities
        return Published(challenge_id, daily.id, weekly.id, members)

    async def record(
        self, actor: int, challenge_id: int, activity_id: int, amount: int
    ) -> ProgressChange:
        service = self.service()
        dashboard = await service.dashboard(actor, challenge_id)
        period = next(
            view.period.start for view in dashboard.activities if view.activity.id == activity_id
        )
        self.event += 1
        return await service.record(
            actor, challenge_id, activity_id, amount, period, f"{self.owner}:{self.event}"
        )


@pytest_asyncio.fixture
async def scenario(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[Scenario]:
    base = 2**51 + randbelow(2**49)
    owner, manager, alice, bob, cara, outsider = range(base, base + 6)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({manager}))
    try:
        for actor, name in zip(
            range(base, base + 6),
            ("Owner", "Manager", "Alice", "Bob", "Cara", "Outsider"),
            strict=True,
        ):
            await users.register(telegram_id=actor, username=None, display_name=name)
        await users.apply_change(manager, owner, RoleAction.GRANT)
        await users.apply_change(manager, outsider, RoleAction.GRANT)
        yield Scenario(sessions, users, owner, manager, alice, bob, cara, outsider)
    finally:
        async with sessions.begin() as session:
            users_ids = select(User.id).where(User.telegram_id.between(base, base + 5))
            challenge_ids = select(Challenge.id).where(Challenge.owner_id.in_(users_ids))
            member_ids = select(Membership.id).where(Membership.challenge_id.in_(challenge_ids))
            await session.execute(
                delete(ProgressEntry).where(ProgressEntry.membership_id.in_(member_ids))
            )
            await session.execute(
                delete(AccessAttempt).where(AccessAttempt.challenge_id.in_(challenge_ids))
            )
            await session.execute(
                delete(Membership).where(Membership.challenge_id.in_(challenge_ids))
            )
            await session.execute(delete(Activity).where(Activity.challenge_id.in_(challenge_ids)))
            await session.execute(delete(Challenge).where(Challenge.owner_id.in_(users_ids)))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(users_ids)))
            await session.execute(delete(User).where(User.telegram_id.between(base, base + 5)))


@pytest.mark.asyncio
async def test_live_totals_count_missing_and_undone_as_zero_and_keep_frequencies_separate(
    scenario: Scenario,
) -> None:
    data = await scenario.seed(scenario.alice, scenario.bob, scenario.cara)
    await scenario.record(scenario.alice, data.id, data.daily, 150)
    await scenario.record(scenario.bob, data.id, data.daily, 50)
    undone = await scenario.record(scenario.cara, data.id, data.daily, 100)
    await scenario.service().undo(scenario.cara, data.id, undone.entry.id)
    await scenario.record(scenario.alice, data.id, data.weekly, 1)

    stats = scenario.stats()
    personal = await stats.report(scenario.alice, data.id, StatsAudience.PERSONAL)
    assert [line.current for line in personal.activities] == [
        PersonalTotal(150, 13),
        PersonalTotal(1, 1),
    ]
    assert personal.activities[0].challenge_total == PersonalTotal(150, 100)
    assert [line.forecast for line in personal.activities] == [0, 0]
    team = await stats.report(scenario.alice, data.id, StatsAudience.TEAM)
    assert [line.current for line in team.activities] == [
        TeamTotal(3, 39, 200, 26, 2),
        TeamTotal(3, 3, 1, 1, 1),
    ]
    assert team.activities[0].challenge_total == TeamTotal(3, 300, 200, 150, 1)
    assert [line.forecast for line in team.activities] == [52, 0]
    individual = await stats.report(
        scenario.manager, data.id, StatsAudience.MEMBER, member_id=data.members[scenario.cara].id
    )
    assert individual.member_name == "Cara" and individual.last_activity is None
    assert individual.activities[0].challenge_total == PersonalTotal(0, 100)


@pytest.mark.asyncio
async def test_small_team_is_hidden_on_current_and_history_but_owner_can_read(
    scenario: Scenario,
) -> None:
    data = await scenario.seed(scenario.alice, scenario.bob)
    await scenario.record(scenario.alice, data.id, data.daily, 150)
    await scenario.record(scenario.bob, data.id, data.daily, 50)
    stats = scenario.stats()
    owner = await stats.report(scenario.owner, data.id, StatsAudience.OWNER)
    assert owner.activities[0].challenge_total == TeamTotal(2, 200, 200, 150, 1)
    assert owner.activities[0].challenge_total.remaining == 50
    team = await stats.report(scenario.alice, data.id, StatsAudience.TEAM)
    assert team.activities[0].current is None and team.activities[0].forecast is None
    assert team.activities[0].challenge_total is None
    history = await stats.history(scenario.alice, data.id, data.daily, StatsAudience.TEAM, 0)
    assert history.rows[0].total is None
    scenario.now = datetime(2030, 2, 1, 10, tzinfo=UTC)
    past = await stats.report(scenario.alice, data.id, StatsAudience.TEAM, ReportScope.CHALLENGE)
    assert past.activities[0].completion is None
    owner_past = await stats.report(
        scenario.owner, data.id, StatsAudience.OWNER, ReportScope.CHALLENGE
    )
    assert owner_past.activities[0].completion == Completion(2, 4)


@pytest.mark.asyncio
async def test_empty_owner_team_and_report_authentication(scenario: Scenario) -> None:
    empty = await scenario.seed()
    populated = await scenario.seed(scenario.alice, scenario.bob)
    stats = scenario.stats()
    report = await stats.report(scenario.owner, empty.id, StatsAudience.OWNER)
    assert report.activities[0].current == TeamTotal(0, 0, 0, 0, 0)
    assert "No eligible participants · —" in stats_texts.report(report, StatsAudience.OWNER)
    with pytest.raises(StatsError):
        await stats.report(scenario.outsider, populated.id, StatsAudience.OWNER)
    with pytest.raises(UserError):
        await stats.report(
            scenario.alice,
            populated.id,
            StatsAudience.MEMBER,
            member_id=populated.members[scenario.bob].id,
        )
    with pytest.raises(StatsError):
        await stats.report(
            scenario.owner,
            empty.id,
            StatsAudience.MEMBER,
            member_id=populated.members[scenario.bob].id,
        )
    with pytest.raises(StatsError):
        await stats.report(scenario.outsider, populated.id, StatsAudience.TEAM)
    with pytest.raises(StatsError):
        await stats.history(scenario.alice, populated.id, empty.daily, StatsAudience.PERSONAL, 0)


@pytest.mark.asyncio
async def test_month_end_forecast_and_final_report_use_week_end_month(scenario: Scenario) -> None:
    data = await scenario.seed(scenario.alice, scenario.bob, scenario.cara)
    await scenario.record(scenario.alice, data.id, data.daily, 100)
    await scenario.record(scenario.alice, data.id, data.weekly, 1)
    scenario.now = datetime(2030, 2, 1, 10, tzinfo=UTC)
    stats = scenario.stats()
    january = await stats.report(
        scenario.alice, data.id, StatsAudience.PERSONAL, ReportScope.MONTH, month=date(2030, 1, 1)
    )
    assert [line.completion for line in january.activities] == [Completion(1, 2), Completion(0, 0)]
    assert january.month and january.month.following == date(2030, 2, 1)
    assert january.activities[1].current == PersonalTotal(1, 1)
    january_team = await stats.report(
        scenario.alice, data.id, StatsAudience.TEAM, ReportScope.MONTH, month=date(2030, 1, 1)
    )
    assert january_team.activities[1].completion == Completion(0, 0)
    forecast = await stats.report(scenario.alice, data.id, StatsAudience.PERSONAL)
    assert [line.forecast for line in forecast.activities] == [0, 0]
    team = await stats.report(scenario.alice, data.id, StatsAudience.TEAM)
    assert [line.forecast for line in team.activities] == [200, 2]
    scenario.now = datetime(2030, 2, 7, tzinfo=UTC)
    final = await stats.report(scenario.alice, data.id, StatsAudience.PERSONAL)
    assert final.scope == ReportScope.CHALLENGE
    assert [line.completion for line in final.activities] == [Completion(1, 8), Completion(1, 2)]
    february = await stats.report(
        scenario.alice, data.id, StatsAudience.PERSONAL, ReportScope.MONTH
    )
    assert february.month and february.month.month.first == date(2030, 2, 1)
    assert february.activities[1].completion == Completion(1, 2)


@pytest.mark.asyncio
async def test_historical_cohorts_include_exit_period_and_keep_small_periods_private(
    scenario: Scenario,
) -> None:
    data = await scenario.seed(scenario.alice, scenario.bob, scenario.cara, scenario.owner)
    await scenario.record(scenario.alice, data.id, data.daily, 100)
    await scenario.record(scenario.bob, data.id, data.daily, 100)
    scenario.now = datetime(2030, 1, 31, 10, tzinfo=UTC)
    await scenario.record(scenario.bob, data.id, data.daily, 75)
    membership = MembershipService(scenario.sessions, scenario.users, clock=lambda: scenario.now)
    bob = data.members[scenario.bob]
    await membership.remove(scenario.owner, data.id, bob.id, bob.revision)
    scenario.now = datetime(2030, 2, 1, 10, tzinfo=UTC)
    cara = data.members[scenario.cara]
    await membership.withdraw(scenario.cara, data.id, cara.id, cara.revision)
    scenario.now = datetime(2030, 2, 3, 10, tzinfo=UTC)
    stats = scenario.stats()
    individual = await stats.report(
        scenario.manager, data.id, StatsAudience.MEMBER, member_id=bob.id
    )
    assert individual.activities[0].completion == Completion(2, 2)
    assert individual.activities[0].challenge_total == PersonalTotal(175, 100)
    assert individual.last_activity and individual.last_activity.recorded_at.day == 31
    owner = await stats.history(scenario.owner, data.id, data.daily, StatsAudience.OWNER, 0)
    by_date = {row.period.start: row.total for row in owner.rows}
    assert by_date[date(2030, 1, 31)] == TeamTotal(4, 52, 75, 13, 1)
    assert by_date[date(2030, 2, 1)] == TeamTotal(3, 39, 0, 0, 0)
    assert by_date[date(2030, 2, 2)] == TeamTotal(2, 26, 0, 0, 0)
    team = await stats.report(scenario.alice, data.id, StatsAudience.TEAM, ReportScope.CHALLENGE)
    assert team.activities[0].completion == Completion(3, 11)
    assert team.activities[0].current is None
    history = await stats.history(scenario.alice, data.id, data.daily, StatsAudience.TEAM, 0)
    assert {row.period.start: row.total for row in history.rows}[date(2030, 2, 2)] is None
    with pytest.raises(StatsError):
        await stats.report(scenario.bob, data.id, StatsAudience.TEAM)
    scenario.now = datetime(2030, 2, 7, tzinfo=UTC)
    removed_final = await stats.report(scenario.bob, data.id, StatsAudience.PERSONAL)
    assert removed_final.activities[1].completion == Completion(0, 1)


@pytest.mark.asyncio
async def test_owner_history_paginates_zero_entry_periods(scenario: Scenario) -> None:
    data = await scenario.seed(scenario.alice, end=date(2030, 2, 20))
    scenario.now = datetime(2030, 2, 21, 10, tzinfo=UTC)
    stats = scenario.stats()
    member = data.members[scenario.alice].id
    first = await stats.history(scenario.owner, member, data.daily, StatsAudience.MEMBER, 0)
    second = await stats.history(scenario.owner, member, data.daily, StatsAudience.MEMBER, 1)
    third = await stats.history(scenario.owner, member, data.daily, StatsAudience.MEMBER, 2)
    assert [len(page.rows) for page in (first, second, third)] == [10, 10, 2]
    assert [page.has_next for page in (first, second, third)] == [True, True, False]
    rows = (*first.rows, *second.rows, *third.rows)
    assert len({row.period.start for row in rows}) == 22
    assert all(row.total == PersonalTotal(0, 5) for row in rows)


@pytest.mark.asyncio
async def test_cancelled_challenge_preserves_interrupted_period_without_counting_it_closed(
    scenario: Scenario,
) -> None:
    data = await scenario.seed(scenario.alice)
    await scenario.record(scenario.alice, data.id, data.daily, 100)
    scenario.now = datetime(2030, 1, 31, 10, tzinfo=UTC)
    await scenario.record(scenario.alice, data.id, data.daily, 60)
    challenges = ChallengeService(
        scenario.sessions, scenario.users, "Asia/Almaty", clock=lambda: scenario.now
    )
    challenge = await challenges.get_challenge(scenario.owner, data.id)
    await challenges.cancel(scenario.owner, data.id, challenge.revision)
    scenario.now = datetime(2030, 2, 7, tzinfo=UTC)
    stats = scenario.stats()
    report = await stats.report(scenario.alice, data.id, StatsAudience.PERSONAL)
    assert report.activities[0].completion == Completion(1, 1)
    assert report.activities[0].current is None and report.activities[0].forecast is None
    assert report.activities[0].challenge_total == PersonalTotal(160, 100)
    history = await stats.history(scenario.alice, data.id, data.daily, StatsAudience.PERSONAL, 0)
    assert [(row.status, row.total) for row in history.rows] == [
        (PeriodStatus.INTERRUPTED, PersonalTotal(60, 13)),
        (PeriodStatus.CLOSED, PersonalTotal(100, 13)),
    ]


@pytest.mark.asyncio
async def test_telegram_reports_keep_names_out_of_team_view_and_reject_forged_owner_button(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = await scenario.seed(scenario.alice, scenario.bob, scenario.cara)
    await scenario.record(scenario.alice, data.id, data.daily, 150)
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
    sent: list[TelegramMethod[object]] = []

    async with Bot("123456:fixture-token") as bot:

        async def request(_bot: Bot, method: TelegramMethod[object], **kwargs: object) -> object:
            sent.append(method)
            return True

        async def press(actor: int, value: str) -> None:
            user = TelegramUser(id=actor, is_bot=False, first_name="Test")
            message = Message(message_id=1, date=PRESTART, chat=Chat(id=actor, type="private"))
            query = CallbackQuery(
                id="stats", from_user=user, chat_instance="test", message=message, data=value
            )
            await dispatcher.feed_update(
                bot, Update(update_id=1, callback_query=query), stats=scenario.stats()
            )

        monkeypatch.setattr(bot.session, "make_request", request)
        await press(
            scenario.alice, StatsPanel(challenge_id=data.id, audience=StatsAudience.TEAM).pack()
        )
        assert (
            isinstance(sent[-1], EditMessageText) and "Raw 150 · Credited 100/300" in sent[-1].text
        )
        assert all(name not in sent[-1].text for name in ("Alice", "Bob", "Cara"))
        await press(
            scenario.alice, StatsPanel(challenge_id=data.id, audience=StatsAudience.OWNER).pack()
        )
        assert isinstance(sent[-1], AnswerCallbackQuery) and sent[-1].show_alert
        await press(
            scenario.owner,
            StatsPanel(
                challenge_id=data.id,
                subject=data.members[scenario.alice].id,
                audience=StatsAudience.MEMBER,
            ).pack(),
        )
        assert isinstance(sent[-1], EditMessageText) and "Alice" in sent[-1].text
        await press(
            scenario.owner,
            StatsHistory(
                key=data.members[scenario.alice].id,
                activity_id=data.daily,
                audience=StatsAudience.MEMBER,
            ).pack(),
        )
        assert isinstance(sent[-1], EditMessageText) and "150/13" in sent[-1].text
        await dispatcher.storage.close()
