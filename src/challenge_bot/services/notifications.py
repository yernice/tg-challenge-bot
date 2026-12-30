import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.enrollment import EnrollmentRepository
from challenge_bot.db.models import Challenge
from challenge_bot.db.notifications import Claim, NotificationRepository, Recipient
from challenge_bot.db.repositories import ChallengesRepository
from challenge_bot.db.stats import StatsRepository
from challenge_bot.domain.challenges import Frequency
from challenge_bot.domain.memberships import (
    EnrollmentError,
    EnrollmentErrorReason,
    MembershipStatus,
)
from challenge_bot.domain.notifications import (
    MAX_ATTEMPTS,
    DeliveryError,
    DeliveryIssue,
    DeliveryRow,
    Notice,
    NoticeKind,
    NotificationTransport,
    OutboxStatus,
    Slot,
    scheduled_slots,
)
from challenge_bot.domain.stats import (
    MIN_TEAM_SIZE,
    Goal,
    PersonalTotal,
    ReportScope,
    StatsAudience,
    StatsError,
    team_total,
)
from challenge_bot.domain.users import Role, UserError
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService, utc_now

SEND_TIMEOUT_SECONDS = 20
REMINDER_FREQUENCIES = {
    NoticeKind.NOON: Frequency.DAILY,
    NoticeKind.DAILY: Frequency.DAILY,
    NoticeKind.WEEKLY: Frequency.WEEKLY,
}


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    pause_until: datetime | None = None


class NotificationService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        users: UserService,
        stats: StatsService,
        transport: NotificationTransport,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._users = users
        self._stats = stats
        self._transport = transport
        self._clock = clock

    async def queue_health(self) -> tuple[int, int]:
        now = self._clock()
        async with self._sessions() as session:
            depth, oldest_due = await NotificationRepository(session).backlog(now)
        return depth, int((now - oldest_due).total_seconds()) if oldest_due is not None else 0

    async def schedule(self) -> int:
        now = self._clock()
        enqueued = 0
        async with self._sessions.begin() as session:
            repository = NotificationRepository(session)
            for challenge in await repository.candidates(now):
                for slot in _slots(challenge, now):
                    enqueued += await repository.enqueue(challenge.id, slot)
        return enqueued

    async def deliver_next(self) -> DeliveryResult | None:
        async with self._sessions.begin() as session:
            claim = await NotificationRepository(session).claim_next(self._clock())
        if claim is None:
            return None
        prepared = await self._prepare(claim)
        if isinstance(prepared, DeliveryIssue):
            await self._skip(claim, prepared)
            return DeliveryResult()
        # Preparation can take time. Check the claim and recipient again before Telegram I/O.
        async with self._sessions() as session:
            now = self._clock()
            target = await NotificationRepository(session).recipient(claim, now)
            issue = _ineligible(target, now)
        if issue is not None:
            await self._skip(claim, issue)
            return DeliveryResult()
        assert target is not None
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await self._transport.send(prepared)
        except TimeoutError:
            return await self._failed(claim, target, now, DeliveryError(DeliveryIssue.TEMPORARY))
        except DeliveryError as error:
            return await self._failed(claim, target, now, error)
        async with self._sessions.begin() as session:
            await NotificationRepository(session).finish(claim, OutboxStatus.SENT, self._clock())
        return DeliveryResult()

    async def _prepare(self, claim: Claim) -> Notice | DeliveryIssue:
        async with self._sessions.begin() as session:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            now = self._clock()
            target = await NotificationRepository(session).recipient(claim, now)
            issue = _ineligible(target, now)
            if issue is not None:
                return issue
            assert target is not None
            job, challenge = target.job, target.challenge
            delivery = Notice(
                target.user.telegram_id, challenge.id, challenge.name, job.kind, job.period_key
            )
            if job.kind == NoticeKind.CANCEL:
                return delivery
            if job.kind == NoticeKind.START or job.kind in REMINDER_FREQUENCIES:
                rows = await ChallengesRepository(session).activities(challenge.id)
                goals = tuple(
                    Goal(row.id, row.name, row.unit, row.frequency, row.target) for row in rows
                )
                if job.kind == NoticeKind.START:
                    return replace(
                        delivery, activity_rows=tuple(DeliveryRow(goal) for goal in goals)
                    )
                return await _progress_notice(session, target, delivery, goals, now)
        return await self._summary(delivery)

    async def _summary(self, notice: Notice) -> Notice | DeliveryIssue:
        monthly = notice.kind == NoticeKind.MONTHLY
        try:
            report = await self._stats.report(
                notice.telegram_id,
                notice.challenge_id,
                StatsAudience.PERSONAL,
                ReportScope.MONTH if monthly else ReportScope.CHALLENGE,
                month=notice.period_key if monthly else None,
            )
        except (UserError, StatsError):
            return DeliveryIssue.INELIGIBLE
        return replace(
            notice,
            activity_rows=tuple(
                DeliveryRow(line.goal, personal=line.challenge_total, completion=line.completion)
                for line in report.activities
                if isinstance(line.challenge_total, PersonalTotal)
            ),
        )

    async def _skip(self, claim: Claim, issue: DeliveryIssue) -> None:
        status = (
            OutboxStatus.EXPIRED if issue == DeliveryIssue.OUTSIDE_WINDOW else OutboxStatus.SKIPPED
        )
        async with self._sessions.begin() as session:
            await NotificationRepository(session).finish(claim, status, self._clock(), issue=issue)

    async def _failed(
        self, claim: Claim, target: Recipient, attempted_at: datetime, error: DeliveryError
    ) -> DeliveryResult:
        now = self._clock()
        issue = error.issue
        pause_until = None
        next_attempt = None
        if issue == DeliveryIssue.RATE_LIMITED:
            pause_until = now + timedelta(seconds=max(1, error.retry_after))
            next_attempt = pause_until
        elif issue == DeliveryIssue.TEMPORARY:
            next_attempt = now + timedelta(seconds=min(900, 60 * 2 ** (claim.attempts - 1)))
        if next_attempt is None or claim.attempts >= MAX_ATTEMPTS:
            status = OutboxStatus.FAILED
        elif next_attempt >= target.job.expires_at:
            status = OutboxStatus.EXPIRED
        else:
            status = OutboxStatus.PENDING
        async with self._sessions.begin() as session:
            repository = NotificationRepository(session)
            updated = await repository.finish(
                claim, status, now, issue=issue, next_attempt=next_attempt
            )
            if updated and issue == DeliveryIssue.BLOCKED:
                await repository.mark_unreachable(target.user.id, now, attempted_at)
        return DeliveryResult(pause_until)

    async def global_setting(self, actor: int, enabled: bool | None = None) -> bool:
        async with self._sessions.begin() as session:
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=enabled is not None
            )
            user = await NotificationRepository(session).user(user_id)
            if enabled is not None:
                user.reminders_enabled = enabled
            return user.reminders_enabled

    async def membership_setting(
        self, actor: int, challenge_id: int, muted: bool | None = None
    ) -> tuple[str, bool]:
        lock = muted is not None
        async with self._sessions.begin() as session:
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=lock
            )
            challenge = await ChallengesRepository(session).get(challenge_id, lock=lock)
            member = await EnrollmentRepository(session).member_for_user(
                challenge_id, user_id, lock=lock
            )
            if challenge is None or member is None or member.status != MembershipStatus.JOINED:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            if muted is not None:
                member.muted = muted
            return challenge.name, member.muted


def _slots(challenge: Challenge, now: datetime) -> tuple[Slot, ...]:
    if challenge.start_date is None or challenge.end_date is None:
        return ()
    return scheduled_slots(
        challenge.status,
        challenge.start_date,
        challenge.end_date,
        challenge.timezone,
        challenge.cancelled_at,
        now,
    )


def _ineligible(target: Recipient | None, now: datetime) -> DeliveryIssue | None:
    if target is None:
        return DeliveryIssue.INELIGIBLE
    job, member, user, challenge = target.job, target.member, target.user, target.challenge
    if now >= job.expires_at:
        return DeliveryIssue.OUTSIDE_WINDOW
    if (
        member.status != MembershipStatus.JOINED
        or member.joined_at > job.due_at
        or member.muted
        or user.suspended_at is not None
        or user.unreachable_at is not None
        or (not user.reminders_enabled and job.kind != NoticeKind.CANCEL)
    ):
        return DeliveryIssue.INELIGIBLE
    if not any(
        slot.kind == job.kind and slot.period_key == job.period_key
        for slot in _slots(challenge, now)
    ):
        return DeliveryIssue.INELIGIBLE
    return None


async def _progress_notice(
    session: AsyncSession, target: Recipient, notice: Notice, goals: tuple[Goal, ...], now: datetime
) -> Notice | DeliveryIssue:
    frequency = REMINDER_FREQUENCIES[notice.kind]
    relevant = tuple(goal for goal in goals if goal.frequency == frequency)
    stats = StatsRepository(session)
    joined = tuple(
        member.id
        for member in await stats.members(notice.challenge_id)
        if member.status == MembershipStatus.JOINED
    )
    reveal_team = len(joined) >= MIN_TEAM_SIZE
    member_id = target.member.id
    totals = await stats.challenge_totals(
        notice.challenge_id,
        now,
        member_id=None if reveal_team else member_id,
    )
    rows = []
    for goal in relevant:
        amounts = totals.get(goal.id, {})
        personal = PersonalTotal(amounts.get(member_id, 0), goal.target)
        team = (
            team_total(goal.target, (amounts.get(joined_id, 0) for joined_id in joined))
            if reveal_team
            else None
        )
        rows.append(DeliveryRow(goal, personal=personal, team=team))
    if not any(row.personal is not None and row.personal.remaining > 0 for row in rows):
        return DeliveryIssue.GOALS_MET
    return replace(notice, activity_rows=tuple(rows))
