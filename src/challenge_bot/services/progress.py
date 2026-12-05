from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.enrollment import EnrollmentRepository
from challenge_bot.db.models import Activity, Challenge, Membership, ProgressEntry
from challenge_bot.db.progress import ProgressRepository
from challenge_bot.db.repositories import ChallengesRepository
from challenge_bot.domain.challenges import MAX_AMOUNT, ActivityDetails, ChallengeSummary, Lifecycle
from challenge_bot.domain.memberships import MembershipStatus, MembershipTab
from challenge_bot.domain.periods import Period, current_period
from challenge_bot.domain.progress import (
    ActivityProgress,
    Dashboard,
    Entry,
    ProgressChange,
    ProgressError,
    ProgressErrorReason,
    RecentEntry,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.users import UserService, utc_now

SUBMISSION_WINDOW = timedelta(seconds=5)
SUBMISSION_LIMIT = 10


class ProgressService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        users: UserService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._users = users
        self._clock = clock

    async def single_active(self, actor: int) -> int | None:
        async with self._sessions() as session:
            user_id, _ = await self._users.authorize_actor(session, actor, Role.PARTICIPANT)
            rows = await EnrollmentRepository(session).own_page(
                user_id,
                MembershipTab.ACTIVE,
                self._clock(),
                offset=0,
                limit=2,
                joined_only=True,
            )
            return rows[0].id if len(rows) == 1 else None

    async def dashboard(self, actor: int, challenge_id: int) -> Dashboard:
        async with self._active(actor, challenge_id) as (session, challenge, member, now):
            rows = await ChallengesRepository(session).activities(challenge_id)
            periods = {row.id: _period(challenge, row, now) for row in rows}
            totals = await ProgressRepository(session).totals(
                member.id, [(key, period.start) for key, period in periods.items()]
            )
            return Dashboard(
                ChallengeService.summarize(challenge, now),
                tuple(_view(row, periods[row.id], totals.get(row.id, 0)) for row in rows),
            )

    async def activity(
        self, actor: int, challenge_id: int, activity_id: int, expected_period: date
    ) -> ActivityProgress:
        async with self._active(actor, challenge_id) as (session, challenge, member, now):
            return await _current(
                ProgressRepository(session), challenge, member, activity_id, expected_period, now
            )

    async def record(
        self,
        actor: int,
        challenge_id: int,
        activity_id: int,
        amount: int,
        expected_period: date,
        source_key: str,
        *,
        preset: bool = False,
    ) -> ProgressChange:
        if type(amount) is not int or not 1 <= amount <= MAX_AMOUNT:
            raise ProgressError(ProgressErrorReason.INVALID_AMOUNT)
        if not 1 <= len(source_key) <= 160 or "\x00" in source_key:
            raise ProgressError(ProgressErrorReason.INVALID_SOURCE)
        async with self._active(actor, challenge_id, lock=True) as (
            session,
            challenge,
            member,
            now,
        ):
            repository = ProgressRepository(session)
            view = await _current(repository, challenge, member, activity_id, expected_period, now)
            existing = await repository.by_source(source_key)
            if existing is not None:
                return _replay(existing, member.id, view, amount)
            if preset and amount not in view.activity.quick_amounts and amount != view.remaining:
                raise ProgressError(ProgressErrorReason.INVALID_PRESET)
            if (
                await repository.count_since(member.user_id, now - SUBMISSION_WINDOW)
                >= SUBMISSION_LIMIT
            ):
                raise ProgressError(ProgressErrorReason.RATE_LIMITED)
            row = await repository.add(
                member.id, activity_id, amount, expected_period, now, source_key
            )
            if row is None:
                existing = await repository.by_source(source_key)
                assert existing is not None
                return _replay(existing, member.id, view, amount)
            return ProgressChange(_entry(row), replace(view, total=view.total + amount), True)

    async def undo(self, actor: int, challenge_id: int, entry_id: int) -> ProgressChange:
        async with self._active(actor, challenge_id, lock=True) as (
            session,
            challenge,
            member,
            now,
        ):
            repository = ProgressRepository(session)
            row = await repository.owned_entry(member.id, entry_id)
            if row is None:
                raise ProgressError(ProgressErrorReason.UNAVAILABLE)
            view = await _current(
                repository, challenge, member, row.activity_id, row.period_start, now
            )
            entry = _entry(row)
            if entry.undone_at is not None:
                return ProgressChange(entry, view, False)
            undone_at = max(now, entry.recorded_at)
            changed = await repository.mark_undone(entry.id, undone_at)
            assert changed  # The challenge and membership locks serialize updates to this entry.
            return ProgressChange(
                replace(entry, undone_at=undone_at),
                replace(view, total=view.total - entry.amount),
                True,
            )

    async def recent(
        self, actor: int, challenge_id: int
    ) -> tuple[ChallengeSummary, list[RecentEntry]]:
        async with self._active(actor, challenge_id) as (session, challenge, member, now):
            rows = await ChallengesRepository(session).activities(challenge_id)
            activities = {row.id: row for row in rows}
            periods = [(row.id, _period(challenge, row, now).start) for row in rows]
            entries = await ProgressRepository(session).recent(member.id, periods)
            return ChallengeService.summarize(challenge, now), [
                RecentEntry(_entry(row), activities[row.activity_id].name) for row in entries
            ]

    @asynccontextmanager
    async def _active(
        self, actor: int, challenge_id: int, *, lock: bool = False
    ) -> AsyncIterator[tuple[AsyncSession, Challenge, Membership, datetime]]:
        # Capture server receipt time before waiting on a transaction or row lock.
        now = self._clock()
        async with self._sessions.begin() as session:
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=lock
            )
            challenge = await ChallengesRepository(session).get(challenge_id, lock=lock)
            if challenge is None:
                raise ProgressError(ProgressErrorReason.UNAVAILABLE)
            member = await EnrollmentRepository(session).member_for_user(
                challenge_id, user_id, lock=lock
            )
            if member is None or member.status != MembershipStatus.JOINED:
                raise ProgressError(ProgressErrorReason.NOT_JOINED)
            if ChallengeService.summarize(challenge, now).lifecycle != Lifecycle.ACTIVE:
                raise ProgressError(ProgressErrorReason.INACTIVE)
            yield session, challenge, member, now


async def _current(
    repository: ProgressRepository,
    challenge: Challenge,
    member: Membership,
    activity_id: int,
    expected_period: date,
    now: datetime,
) -> ActivityProgress:
    activity = await repository.activity(challenge.id, activity_id)
    if activity is None:
        raise ProgressError(ProgressErrorReason.UNAVAILABLE)
    period = _period(challenge, activity, now)
    if expected_period != period.start:
        raise ProgressError(ProgressErrorReason.STALE)
    totals = await repository.totals(member.id, [(activity_id, period.start)])
    return _view(activity, period, totals.get(activity_id, 0))


def _period(challenge: Challenge, activity: Activity, now: datetime) -> Period:
    assert challenge.start_date is not None and challenge.end_date is not None
    period = current_period(
        challenge.start_date, challenge.end_date, challenge.timezone, activity.frequency, now
    )
    assert period is not None
    return period


def _view(activity: Activity, period: Period, total: int) -> ActivityProgress:
    details = ActivityDetails(
        activity.id,
        activity.name,
        activity.description,
        activity.unit,
        activity.frequency,
        activity.target,
        tuple(activity.quick_amounts),
    )
    return ActivityProgress(activity.challenge_id, details, period, total)


def _entry(row: ProgressEntry) -> Entry:
    return Entry(
        row.id, row.activity_id, row.amount, row.period_start, row.recorded_at, row.undone_at
    )


def _replay(
    row: ProgressEntry, membership_id: int, view: ActivityProgress, amount: int
) -> ProgressChange:
    if (
        row.membership_id != membership_id
        or row.activity_id != view.activity.id
        or row.period_start != view.period.start
        or row.amount != amount
    ):
        raise ProgressError(ProgressErrorReason.INVALID_SOURCE)
    return ProgressChange(_entry(row), view, False)
