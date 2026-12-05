from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import Activity, Membership, ProgressEntry

type ActivityPeriod = tuple[int, date]


class ProgressRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def activity(self, challenge_id: int, activity_id: int) -> Activity | None:
        return await self._session.scalar(
            select(Activity).where(
                Activity.challenge_id == challenge_id, Activity.id == activity_id
            )
        )

    async def totals(self, membership_id: int, periods: Sequence[ActivityPeriod]) -> dict[int, int]:
        query = (
            select(ProgressEntry.activity_id, func.sum(ProgressEntry.amount))
            .where(
                ProgressEntry.membership_id == membership_id,
                ProgressEntry.undone_at.is_(None),
                tuple_(ProgressEntry.activity_id, ProgressEntry.period_start).in_(periods),
            )
            .group_by(ProgressEntry.activity_id)
        )
        return dict((activity, amount) for activity, amount in await self._session.execute(query))

    async def recent(
        self, membership_id: int, periods: Sequence[ActivityPeriod]
    ) -> list[ProgressEntry]:
        query = (
            select(ProgressEntry)
            .where(
                ProgressEntry.membership_id == membership_id,
                ProgressEntry.undone_at.is_(None),
                tuple_(ProgressEntry.activity_id, ProgressEntry.period_start).in_(periods),
            )
            .order_by(ProgressEntry.recorded_at.desc(), ProgressEntry.id.desc())
            .limit(10)
        )
        return list(await self._session.scalars(query))

    async def by_source(self, source_key: str) -> ProgressEntry | None:
        return await self._session.scalar(
            select(ProgressEntry).where(ProgressEntry.source_key == source_key)
        )

    async def owned_entry(self, membership_id: int, entry_id: int) -> ProgressEntry | None:
        return await self._session.scalar(
            select(ProgressEntry).where(
                ProgressEntry.membership_id == membership_id, ProgressEntry.id == entry_id
            )
        )

    async def count_since(self, user_id: int, since: datetime) -> int:
        count = await self._session.scalar(
            select(func.count())
            .select_from(ProgressEntry)
            .join(Membership, Membership.id == ProgressEntry.membership_id)
            .where(Membership.user_id == user_id, ProgressEntry.recorded_at >= since)
        )
        assert count is not None
        return count

    async def add(
        self,
        membership_id: int,
        activity_id: int,
        amount: int,
        period_start: date,
        recorded_at: datetime,
        source_key: str,
    ) -> ProgressEntry | None:
        query = (
            insert(ProgressEntry)
            .values(
                membership_id=membership_id,
                activity_id=activity_id,
                amount=amount,
                period_start=period_start,
                recorded_at=recorded_at,
                source_key=source_key,
            )
            .on_conflict_do_nothing(constraint="uq_progress_entries_source_key")
            .returning(ProgressEntry)
        )
        return await self._session.scalar(query)

    async def mark_undone(self, entry_id: int, now: datetime) -> bool:
        query = (
            update(ProgressEntry)
            .where(ProgressEntry.id == entry_id, ProgressEntry.undone_at.is_(None))
            .values(undone_at=now)
            .returning(ProgressEntry.id)
        )
        return await self._session.scalar(query) is not None
