from datetime import date, datetime

from sqlalchemy import Date, DateTime, and_, cast, delete, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import ScalarSelect

from challenge_bot.db.models import AccessAttempt, Challenge, Membership, User
from challenge_bot.domain.challenges import ChallengeStatus
from challenge_bot.domain.memberships import MembershipStatus, MembershipTab


def _local_date(now: datetime) -> ColumnElement[date]:
    return cast(func.timezone(Challenge.timezone, literal(now, DateTime(timezone=True))), Date)


def _joined_count() -> ScalarSelect[int]:
    return (
        select(func.count())
        .select_from(Membership)
        .where(
            Membership.challenge_id == Challenge.id,
            Membership.status == MembershipStatus.JOINED,
        )
        .correlate(Challenge)
        .scalar_subquery()
    )


class EnrollmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def search(
        self, query: str, now: datetime, *, offset: int, limit: int
    ) -> list[tuple[Challenge, int]]:
        exact_code = Challenge.code == query.lower()
        statement = (
            select(Challenge, _joined_count())
            .where(
                Challenge.status == ChallengeStatus.PUBLISHED,
                Challenge.start_date > _local_date(now),
                or_(exact_code, Challenge.name.icontains(query, autoescape=True)),
            )
            .order_by(exact_code.desc(), Challenge.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [(challenge, count) for challenge, count in await self._session.execute(statement)]

    async def by_code(self, code: str) -> Challenge | None:
        return await self._session.scalar(select(Challenge).where(Challenge.code == code))

    async def own_page(
        self,
        user_id: int,
        tab: MembershipTab,
        now: datetime,
        *,
        offset: int,
        limit: int,
        joined_only: bool = False,
    ) -> list[Challenge]:
        today = _local_date(now)
        published = Challenge.status == ChallengeStatus.PUBLISHED
        match tab:
            case MembershipTab.UPCOMING:
                visible = and_(published, Challenge.start_date > today)
            case MembershipTab.ACTIVE:
                visible = and_(
                    published, Challenge.start_date <= today, Challenge.end_date >= today
                )
            case MembershipTab.COMPLETED:
                visible = or_(
                    Challenge.status == ChallengeStatus.CANCELLED,
                    and_(published, Challenge.end_date < today),
                )
        statement = (
            select(Challenge)
            .join(Membership, Membership.challenge_id == Challenge.id)
            .where(Membership.user_id == user_id, visible)
            .order_by(Challenge.start_date.desc(), Challenge.id.desc())
            .offset(offset)
            .limit(limit)
        )
        if joined_only:
            statement = statement.where(Membership.status == MembershipStatus.JOINED)
        return list(await self._session.scalars(statement))

    async def joined_count(self, challenge_id: int) -> int:
        count = await self._session.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.challenge_id == challenge_id,
                Membership.status == MembershipStatus.JOINED,
            )
        )
        assert count is not None
        return count

    async def member_for_user(
        self, challenge_id: int, user_id: int, *, lock: bool = False
    ) -> Membership | None:
        query = select(Membership).where(
            Membership.challenge_id == challenge_id, Membership.user_id == user_id
        )
        return await self._session.scalar(query.with_for_update() if lock else query)

    async def member_by_id(
        self, challenge_id: int, membership_id: int, *, lock: bool = False
    ) -> Membership | None:
        query = select(Membership).where(
            Membership.challenge_id == challenge_id, Membership.id == membership_id
        )
        return await self._session.scalar(query.with_for_update() if lock else query)

    async def add_member(self, challenge_id: int, user_id: int, now: datetime) -> Membership:
        member = Membership(challenge_id=challenge_id, user_id=user_id, joined_at=now)
        self._session.add(member)
        await self._session.flush()
        return member

    async def roster(
        self, challenge_id: int, *, offset: int, limit: int
    ) -> list[tuple[Membership, User]]:
        query = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.challenge_id == challenge_id)
            .order_by(Membership.id)
            .offset(offset)
            .limit(limit)
        )
        return [(member, user) for member, user in await self._session.execute(query)]

    async def participant(
        self, challenge_id: int, membership_id: int
    ) -> tuple[Membership, User] | None:
        query = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.challenge_id == challenge_id, Membership.id == membership_id)
        )
        row = (await self._session.execute(query)).one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def failed_counts(
        self, user_id: int, challenge_id: int, cutoff: datetime
    ) -> tuple[int, int]:
        counts = select(
            func.count(), func.count().filter(AccessAttempt.challenge_id == challenge_id)
        ).where(
            AccessAttempt.user_id == user_id,
            AccessAttempt.attempted_at > cutoff,
            AccessAttempt.accepted.is_(False),
        )
        total, per_challenge = (await self._session.execute(counts)).one()
        return total, per_challenge

    async def prune_attempts(self, cutoff: datetime) -> None:
        expired = (
            select(AccessAttempt.id)
            .where(AccessAttempt.attempted_at <= cutoff)
            .order_by(AccessAttempt.attempted_at, AccessAttempt.id)
            .limit(200)
            .with_for_update(skip_locked=True)
        )
        await self._session.execute(delete(AccessAttempt).where(AccessAttempt.id.in_(expired)))

    async def reserve_attempt(self, user_id: int, challenge_id: int, now: datetime) -> int:
        attempt = AccessAttempt(user_id=user_id, challenge_id=challenge_id, attempted_at=now)
        self._session.add(attempt)
        await self._session.flush()
        return attempt.id

    async def accept_attempt(self, attempt_id: int) -> None:
        await self._session.execute(
            update(AccessAttempt).where(AccessAttempt.id == attempt_id).values(accepted=True)
        )
