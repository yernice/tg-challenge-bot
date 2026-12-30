import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from secrets import randbelow

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from challenge_bot.db.models import (
    AccessAttempt,
    Activity,
    AuditEvent,
    Challenge,
    Membership,
    NotificationOutbox,
    ProgressEntry,
    User,
)
from challenge_bot.db.notifications import NotificationRepository
from challenge_bot.domain.challenges import ActivityField, ChallengeDetails, ChallengeField
from challenge_bot.domain.memberships import EnrollmentError, MembershipInfo
from challenge_bot.domain.notifications import (
    CLAIM_DURATION,
    MAX_ATTEMPTS,
    DeliveryError,
    DeliveryIssue,
    Notice,
    NoticeKind,
    OutboxStatus,
)
from challenge_bot.domain.stats import Completion, PersonalTotal, TeamTotal
from challenge_bot.domain.users import RoleAction, UserError
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.notifications import NotificationService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService

PRESTART = datetime(2029, 12, 31, 0, tzinfo=UTC)
SUNDAY = datetime(2030, 1, 6, 15, tzinfo=UTC)


@dataclass(slots=True)
class FakeTransport:
    errors: list[DeliveryError] = field(default_factory=list)
    sent: list[Notice] = field(default_factory=list)
    attempts: int = 0

    async def send(self, notice: Notice) -> None:
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append(notice)


@dataclass(slots=True)
class Scenario:
    sessions: async_sessionmaker[AsyncSession]
    users: UserService
    owner: int
    actors: tuple[int, ...]
    now: datetime = PRESTART
    transport: FakeTransport = field(default_factory=FakeTransport)
    members: dict[int, MembershipInfo] = field(default_factory=dict)

    def clock(self) -> datetime:
        return self.now

    def notifications(self) -> NotificationService:
        stats = StatsService(self.sessions, self.users, clock=self.clock)
        return NotificationService(
            self.sessions, self.users, stats, self.transport, clock=self.clock
        )

    def challenges(self) -> ChallengeService:
        return ChallengeService(self.sessions, self.users, "Asia/Almaty", clock=self.clock)

    def enrollment(self) -> MembershipService:
        return MembershipService(self.sessions, self.users, clock=self.clock)

    async def seed(self, *actors: int) -> ChallengeDetails:
        challenges = self.challenges()
        draft = await challenges.create_draft(self.owner, "Notification challenge")
        identifier = draft.summary.id
        await challenges.set_dates(self.owner, identifier, "2030-01-02", "2030-02-06")
        await challenges.set_field(self.owner, identifier, ChallengeField.CAPACITY, "10")
        for name, frequency, target in (("Read", "DAILY", "100"), ("Journal", "WEEKLY", "1")):
            draft = await challenges.add_activity(
                self.owner,
                identifier,
                {
                    ActivityField.NAME: name,
                    ActivityField.DESCRIPTION: "",
                    ActivityField.UNIT: "pages",
                    ActivityField.FREQUENCY: frequency,
                    ActivityField.TARGET: target,
                    ActivityField.QUICK_AMOUNTS: target,
                },
            )
        published = await challenges.publish(self.owner, identifier, draft.revision)
        for actor in actors:
            self.members[actor] = await self.enrollment().join(
                actor, identifier, published.access_code
            )
        return published.challenge

    async def record(self, actor: int, challenge_id: int, activity_id: int, amount: int) -> None:
        progress = ProgressService(self.sessions, self.users, clock=self.clock)
        dashboard = await progress.dashboard(actor, challenge_id)
        period = next(
            item.period for item in dashboard.activities if item.activity.id == activity_id
        )
        await progress.record(actor, challenge_id, activity_id, amount, period.start, str(actor))

    async def jobs(self, challenge_id: int) -> list[NotificationOutbox]:
        async with self.sessions() as session:
            return list(
                await session.scalars(
                    select(NotificationOutbox)
                    .join(Membership)
                    .where(Membership.challenge_id == challenge_id)
                    .order_by(NotificationOutbox.id)
                )
            )

    async def drain(self, service: NotificationService) -> None:
        for _ in range(20):
            if await service.deliver_next() is None:
                return
        pytest.fail("The worker did not drain its available jobs")


@pytest_asyncio.fixture
async def scenario(engine: AsyncEngine, migrated_database: None) -> AsyncIterator[Scenario]:
    base = 2**51 + randbelow(2**49)
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, frozenset({base}))
    actors = tuple(range(base + 1, base + 5))
    try:
        for actor in (base, *actors):
            await users.register(telegram_id=actor, username=None, display_name=f"User {actor}")
        yield Scenario(sessions, users, base, actors)
    finally:
        async with sessions.begin() as session:
            user_ids = select(User.id).where(User.telegram_id.between(base, actors[-1]))
            challenges = select(Challenge.id).where(Challenge.owner_id.in_(user_ids))
            members = select(Membership.id).where(Membership.challenge_id.in_(challenges))
            for model in (NotificationOutbox, ProgressEntry):
                await session.execute(delete(model).where(model.membership_id.in_(members)))
            for challenge_model in (AccessAttempt, Membership, Activity):
                await session.execute(
                    delete(challenge_model).where(challenge_model.challenge_id.in_(challenges))
                )
            await session.execute(delete(Challenge).where(Challenge.owner_id.in_(user_ids)))
            await session.execute(delete(AuditEvent).where(AuditEvent.actor_user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.telegram_id.between(base, actors[-1])))


@pytest.mark.asyncio
async def test_dedup_restart_frequency_and_current_privacy_safe_totals(scenario: Scenario) -> None:
    alice, bob, cara, _ = scenario.actors
    challenge = await scenario.seed(alice, bob, cara)
    identifier = challenge.summary.id
    scenario.now = SUNDAY
    initial = scenario.notifications()
    assert sum(await asyncio.gather(initial.schedule(), scenario.notifications().schedule())) == 6
    assert await initial.schedule() == 0
    await scenario.record(bob, identifier, challenge.activities[0].id, 150)
    await scenario.record(alice, identifier, challenge.activities[0].id, 50)

    restarted = scenario.notifications()
    await scenario.drain(restarted)
    alice_daily = next(
        notice
        for notice in scenario.transport.sent
        if notice.kind == NoticeKind.DAILY and notice.telegram_id == alice
    )
    (row,) = alice_daily.activity_rows
    assert row.personal == PersonalTotal(50, 100)
    assert row.team == TeamTotal(3, 300, 200, 150, 1)
    assert all(
        notice.telegram_id != bob
        for notice in scenario.transport.sent
        if notice.kind == NoticeKind.DAILY
    )
    weekly = [notice for notice in scenario.transport.sent if notice.kind == NoticeKind.WEEKLY]
    assert len(weekly) == 3
    assert all(notice.activity_rows[0].goal.name == "Journal" for notice in weekly)
    assert all(notice.period_key == date(2030, 1, 2) for notice in weekly)
    assert len(scenario.transport.sent) == 5
    assert await restarted.schedule() == 0
    assert await restarted.deliver_next() is None
    assert len(await scenario.jobs(identifier)) == 6


@pytest.mark.asyncio
async def test_noon_and_evening_have_separate_jobs_and_recheck_progress(scenario: Scenario) -> None:
    alice, bob, *_ = scenario.actors
    challenge = await scenario.seed(alice, bob)
    identifier = challenge.summary.id
    activity = challenge.activities[0].id
    evening = SUNDAY + timedelta(days=1)
    scenario.now = evening - timedelta(hours=8)

    service = scenario.notifications()
    assert await service.schedule() == 2
    await scenario.drain(service)
    assert len(scenario.transport.sent) == 2
    for notice in scenario.transport.sent:
        assert notice.kind == NoticeKind.NOON
        (row,) = notice.activity_rows
        assert row.goal.id == activity
        assert row.personal == PersonalTotal(0, 100)
    await scenario.record(alice, identifier, activity, 100)
    await scenario.record(bob, identifier, activity, 25)
    assert await scenario.notifications().schedule() == 0

    scenario.now = evening
    restarted = scenario.notifications()
    assert await restarted.schedule() == 2
    await scenario.drain(restarted)
    assert len(scenario.transport.sent) == 3
    last = scenario.transport.sent[-1]
    assert last.kind == NoticeKind.DAILY
    assert last.telegram_id == bob
    assert last.period_key == scenario.transport.sent[0].period_key
    assert last.activity_rows[0].personal == PersonalTotal(25, 100)
    assert await restarted.schedule() == 0
    assert await restarted.deliver_next() is None
    assert {
        (job.membership_id, job.kind, job.status) for job in await scenario.jobs(identifier)
    } == {
        (scenario.members[alice].id, NoticeKind.NOON, OutboxStatus.SENT),
        (scenario.members[bob].id, NoticeKind.NOON, OutboxStatus.SENT),
        (scenario.members[alice].id, NoticeKind.DAILY, OutboxStatus.SKIPPED),
        (scenario.members[bob].id, NoticeKind.DAILY, OutboxStatus.SENT),
    }

    scenario.now = evening + timedelta(hours=16)
    assert await restarted.schedule() == 2
    await scenario.drain(restarted)
    assert len(scenario.transport.sent) == 4
    last = scenario.transport.sent[-1]
    assert (last.kind, last.telegram_id) == (NoticeKind.NOON, bob)
    assert last.activity_rows[0].personal == PersonalTotal(25, 100)


@pytest.mark.asyncio
async def test_expired_claim_recovery_and_concurrent_claim_fencing(scenario: Scenario) -> None:
    challenge = await scenario.seed(scenario.actors[0])
    scenario.now = SUNDAY + timedelta(days=1)
    service = scenario.notifications()
    assert await service.schedule() == 1

    async with scenario.sessions.begin() as first:
        abandoned = await NotificationRepository(first).claim_next(scenario.now)
        assert abandoned is not None
        async with scenario.sessions.begin() as concurrent:
            assert await NotificationRepository(concurrent).claim_next(scenario.now) is None
    assert await service.deliver_next() is None

    scenario.now += CLAIM_DURATION
    async with scenario.sessions.begin() as session:
        repository = NotificationRepository(session)
        recovered = await repository.claim_next(scenario.now)
        assert recovered is not None and recovered.attempts == 2
        assert recovered.token != abandoned.token
        assert not await repository.finish(abandoned, OutboxStatus.SENT, scenario.now)
    scenario.now += CLAIM_DURATION
    await scenario.drain(scenario.notifications())
    (job,) = await scenario.jobs(challenge.summary.id)
    assert job.status == OutboxStatus.SENT and job.attempts == 3
    assert len(scenario.transport.sent) == 1
    assert scenario.transport.sent[0].activity_rows[0].team is None


@pytest.mark.asyncio
async def test_pending_jobs_recheck_mute_suspension_removal_and_withdrawal(
    scenario: Scenario,
) -> None:
    muted, suspended, removed, withdrawn = scenario.actors
    data = await scenario.seed(*scenario.actors)
    identifier = data.summary.id
    scenario.now = SUNDAY + timedelta(days=1)
    service = scenario.notifications()
    assert await service.global_setting(muted) is True
    assert await service.schedule() == 4
    _, is_muted = await service.membership_setting(muted, identifier, True)
    assert is_muted
    await scenario.users.apply_change(scenario.owner, suspended, RoleAction.SUSPEND)
    removed_member = scenario.members[removed]
    withdrawn_member = scenario.members[withdrawn]
    await scenario.enrollment().remove(
        scenario.owner, identifier, removed_member.id, removed_member.revision
    )
    await scenario.enrollment().withdraw(
        withdrawn, identifier, withdrawn_member.id, withdrawn_member.revision
    )
    await scenario.drain(service)
    assert scenario.transport.attempts == 0
    assert {job.status for job in await scenario.jobs(identifier)} == {OutboxStatus.SKIPPED}
    scenario.now += timedelta(days=1)
    assert await service.schedule() == 0
    with pytest.raises(EnrollmentError):
        await service.membership_setting(removed, identifier, False)
    with pytest.raises(UserError):
        await service.global_setting(suspended, True)


@pytest.mark.asyncio
async def test_global_optout_and_cancellation_exception(scenario: Scenario) -> None:
    normal, globally_off, muted, _ = scenario.actors
    challenge = await scenario.seed(normal, globally_off, muted)
    identifier = challenge.summary.id
    scenario.now = SUNDAY
    service = scenario.notifications()
    assert await service.global_setting(globally_off, False) is False
    await service.membership_setting(muted, identifier, True)
    assert await service.schedule() == 2
    await scenario.challenges().cancel(scenario.owner, identifier, challenge.revision)
    assert await service.schedule() == 2
    await scenario.drain(service)
    assert {notice.telegram_id for notice in scenario.transport.sent} == {normal, globally_off}
    assert [notice.kind for notice in scenario.transport.sent] == [NoticeKind.CANCEL] * 2
    scenario.now += timedelta(days=1)
    assert await service.schedule() == 0
    assert await service.deliver_next() is None


@pytest.mark.asyncio
async def test_forbidden_marks_unreachable_until_start_and_keeps_preferences(
    scenario: Scenario,
) -> None:
    actor = scenario.actors[0]
    await scenario.seed(actor)
    scenario.now = SUNDAY + timedelta(days=1)
    service = scenario.notifications()
    scenario.transport.errors.append(DeliveryError(DeliveryIssue.BLOCKED))
    assert await service.schedule() == 1
    await scenario.drain(service)
    assert scenario.transport.attempts == 1
    scenario.now += timedelta(days=1)
    assert await service.schedule() == 0
    assert await service.global_setting(actor, False) is False
    await scenario.users.register(telegram_id=actor, username=None, display_name="Returned")
    assert await service.global_setting(actor) is False
    assert await service.global_setting(actor, True) is True
    assert await service.schedule() == 1
    await scenario.drain(service)
    assert len(scenario.transport.sent) == 1


@pytest.mark.asyncio
async def test_rate_limit_then_transient_then_permanent(scenario: Scenario) -> None:
    challenge = await scenario.seed(scenario.actors[0])
    scenario.now = SUNDAY + timedelta(days=1)
    service = scenario.notifications()
    scenario.transport.errors.extend(
        [
            DeliveryError(DeliveryIssue.RATE_LIMITED, 90),
            DeliveryError(DeliveryIssue.TEMPORARY),
            DeliveryError(DeliveryIssue.PERMANENT),
        ]
    )
    assert await service.schedule() == 1
    result = await service.deliver_next()
    assert result is not None and result.pause_until == scenario.now + timedelta(seconds=90)
    scenario.now += timedelta(seconds=89)
    assert await service.deliver_next() is None
    scenario.now += timedelta(seconds=1)
    assert await service.deliver_next() is not None
    scenario.now += timedelta(seconds=119)
    assert await service.deliver_next() is None
    scenario.now += timedelta(seconds=1)
    await scenario.drain(service)
    (job,) = await scenario.jobs(challenge.summary.id)
    assert job.status == OutboxStatus.FAILED and job.attempts == 3
    assert job.sanitized_error == DeliveryIssue.PERMANENT.value


@pytest.mark.asyncio
async def test_stale_window_and_finite_retries(scenario: Scenario) -> None:
    challenge = await scenario.seed(scenario.actors[0])
    scenario.now = SUNDAY + timedelta(days=1)
    service = scenario.notifications()
    assert await service.schedule() == 1
    assert await service.queue_health() == (1, 0)
    scenario.now += timedelta(hours=2)
    assert await service.queue_health() == (0, 0)
    assert await service.deliver_next() is None
    assert await service.schedule() == 0
    scenario.now = SUNDAY + timedelta(days=2)
    assert await service.schedule() == 1
    scenario.transport.errors.extend(DeliveryError(DeliveryIssue.TEMPORARY) for _ in range(6))
    for attempt in range(MAX_ATTEMPTS):
        assert await service.deliver_next() is not None
        scenario.now += timedelta(seconds=60 * 2**attempt)
    assert await service.deliver_next() is None
    stale, exhausted = await scenario.jobs(challenge.summary.id)
    assert stale.status == OutboxStatus.EXPIRED and stale.attempts == 0
    assert exhausted.status == OutboxStatus.FAILED and exhausted.attempts == MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_start_monthly_and_final_reports_include_clipped_week(scenario: Scenario) -> None:
    actor = scenario.actors[0]
    challenge = await scenario.seed(actor)
    identifier = challenge.summary.id
    service = scenario.notifications()
    for when, kind in (
        (datetime(2030, 1, 1, 19, tzinfo=UTC), NoticeKind.START),
        (datetime(2030, 2, 1, 4, tzinfo=UTC), NoticeKind.MONTHLY),
        (datetime(2030, 2, 7, 4, tzinfo=UTC), NoticeKind.FINAL),
    ):
        scenario.now = when
        if kind == NoticeKind.FINAL:
            scenario.now -= timedelta(days=1)
            await scenario.record(actor, identifier, challenge.activities[1].id, 1)
            scenario.now = when
        assert await service.schedule() == 1
        await scenario.drain(service)
        assert scenario.transport.sent[-1].kind == kind
    start, monthly, final = scenario.transport.sent
    assert [row.goal.name for row in start.activity_rows] == ["Read", "Journal"]
    assert monthly.period_key == date(2030, 1, 1)
    assert monthly.activity_rows[1].completion == Completion(0, 4)
    assert final.activity_rows[1].completion == Completion(1, 6)
