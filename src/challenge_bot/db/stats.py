from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Integer,
    and_,
    column,
    func,
    or_,
    select,
    tuple_,
    values,
)
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import Activity, Membership, ProgressEntry, User
from challenge_bot.domain.stats import LastActivity

type PeriodKey = tuple[int, date]
type MemberTotals = dict[PeriodKey, dict[int, int]]
type ClosedGoalPeriod = tuple[int, date, datetime, datetime, int]


class StatsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def members(self, challenge_id: int) -> list[Membership]:
        rows = await self._session.scalars(
            select(Membership).where(Membership.challenge_id == challenge_id)
        )
        return list(rows)

    async def member(self, member_id: int) -> tuple[Membership, str] | None:
        row = (
            await self._session.execute(
                select(Membership, User.display_name)
                .join(User, User.id == Membership.user_id)
                .where(Membership.id == member_id)
            )
        ).one_or_none()
        return (row[0], row[1]) if row else None

    async def challenge_totals(
        self, challenge_id: int, observed_at: datetime, *, member_id: int | None = None
    ) -> dict[int, dict[int, int]]:
        query = (
            select(
                ProgressEntry.activity_id,
                ProgressEntry.membership_id,
                func.sum(ProgressEntry.amount),
            )
            .join(Membership, Membership.id == ProgressEntry.membership_id)
            .where(
                Membership.challenge_id == challenge_id,
                ProgressEntry.undone_at.is_(None),
                ProgressEntry.recorded_at <= observed_at,
            )
            .group_by(ProgressEntry.activity_id, ProgressEntry.membership_id)
        )
        if member_id is not None:
            query = query.where(ProgressEntry.membership_id == member_id)
        totals: dict[int, dict[int, int]] = {}
        for activity_id, membership_id, amount in await self._session.execute(query):
            totals.setdefault(activity_id, {})[membership_id] = amount
        return totals

    async def totals(
        self,
        challenge_id: int,
        periods: Sequence[PeriodKey],
        observed_at: datetime,
        *,
        member_id: int | None = None,
    ) -> MemberTotals:
        if not periods:
            return {}
        query = (
            select(
                ProgressEntry.activity_id,
                ProgressEntry.period_start,
                ProgressEntry.membership_id,
                func.sum(ProgressEntry.amount),
            )
            .join(Membership, Membership.id == ProgressEntry.membership_id)
            .where(
                Membership.challenge_id == challenge_id,
                ProgressEntry.undone_at.is_(None),
                ProgressEntry.recorded_at <= observed_at,
                tuple_(ProgressEntry.activity_id, ProgressEntry.period_start).in_(periods),
            )
            .group_by(
                ProgressEntry.activity_id, ProgressEntry.period_start, ProgressEntry.membership_id
            )
        )
        if member_id is not None:
            query = query.where(ProgressEntry.membership_id == member_id)
        totals: MemberTotals = {}
        for activity_id, period_start, membership_id, amount in await self._session.execute(query):
            totals.setdefault((activity_id, period_start), {})[membership_id] = amount
        return totals

    async def completions(
        self, challenge_id: int, periods: Sequence[ClosedGoalPeriod], observed_at: datetime
    ) -> dict[PeriodKey, int]:
        if not periods:
            return {}
        requested = (
            values(
                column("activity_id", BigInteger),
                column("period_start", Date),
                column("starts_at", DateTime(timezone=True)),
                column("ends_at", DateTime(timezone=True)),
                column("target", Integer),
            )
            .data(periods)
            .cte("requested_periods")
        )
        # Group by member before comparing each total with its activity target.
        per_member = (
            select(ProgressEntry.activity_id, ProgressEntry.period_start)
            .join(
                requested,
                and_(
                    requested.c.activity_id == ProgressEntry.activity_id,
                    requested.c.period_start == ProgressEntry.period_start,
                ),
            )
            .join(Membership, Membership.id == ProgressEntry.membership_id)
            .where(
                Membership.challenge_id == challenge_id,
                Membership.joined_at < requested.c.ends_at,
                or_(
                    Membership.ended_at.is_(None),
                    Membership.ended_at
                    > func.greatest(Membership.joined_at, requested.c.starts_at),
                ),
                ProgressEntry.undone_at.is_(None),
                ProgressEntry.recorded_at <= observed_at,
            )
            .group_by(
                ProgressEntry.activity_id,
                ProgressEntry.period_start,
                ProgressEntry.membership_id,
                requested.c.target,
            )
            .having(func.sum(ProgressEntry.amount) >= requested.c.target)
            .subquery()
        )
        query = select(per_member.c.activity_id, per_member.c.period_start, func.count()).group_by(
            per_member.c.activity_id, per_member.c.period_start
        )
        return {
            (activity_id, period_start): count
            for activity_id, period_start, count in await self._session.execute(query)
        }

    async def last_activity(self, membership_id: int, observed_at: datetime) -> LastActivity | None:
        row = (
            await self._session.execute(
                select(Activity.name, ProgressEntry.recorded_at)
                .join(Activity, Activity.id == ProgressEntry.activity_id)
                .where(
                    ProgressEntry.membership_id == membership_id,
                    ProgressEntry.undone_at.is_(None),
                    ProgressEntry.recorded_at <= observed_at,
                )
                .order_by(ProgressEntry.recorded_at.desc(), ProgressEntry.id.desc())
                .limit(1)
            )
        ).one_or_none()
        return LastActivity(*row) if row else None
