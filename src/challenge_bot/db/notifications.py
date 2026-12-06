from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, Text, and_, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import Challenge, Membership, NotificationOutbox, User
from challenge_bot.domain.challenges import ChallengeStatus
from challenge_bot.domain.memberships import MembershipStatus
from challenge_bot.domain.notifications import (
    CLAIM_DURATION,
    MAX_ATTEMPTS,
    NOTICE_GRACE,
    DeliveryIssue,
    NoticeKind,
    OutboxStatus,
    Slot,
)


@dataclass(frozen=True, slots=True)
class Claim:
    id: int
    token: UUID
    attempts: int


@dataclass(frozen=True, slots=True)
class Recipient:
    job: NotificationOutbox
    member: Membership
    user: User
    challenge: Challenge


class NotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def backlog(self, now: datetime) -> tuple[int, datetime | None]:
        query = select(func.count(), func.min(NotificationOutbox.due_at)).where(
            NotificationOutbox.status.in_((OutboxStatus.PENDING, OutboxStatus.CLAIMED)),
            NotificationOutbox.due_at <= now,
            NotificationOutbox.expires_at > now,
        )
        depth, oldest_due = (await self._session.execute(query)).one()
        return depth, oldest_due

    async def candidates(self, now: datetime) -> list[Challenge]:
        # UTC date bounds cover all local dates that can still be in a delivery window.
        today = now.date()
        query = select(Challenge).where(
            or_(
                and_(
                    Challenge.status == ChallengeStatus.PUBLISHED,
                    Challenge.start_date <= today + timedelta(days=1),
                    Challenge.end_date >= today - timedelta(days=3),
                ),
                and_(
                    Challenge.status == ChallengeStatus.CANCELLED,
                    Challenge.cancelled_at > now - NOTICE_GRACE,
                    Challenge.cancelled_at <= now,
                ),
            )
        )
        return list(await self._session.scalars(query))

    async def enqueue(self, challenge_id: int, slot: Slot) -> int:
        timestamp = DateTime(timezone=True)
        recipients = (
            select(
                Membership.id,
                literal(slot.kind.value, Text),
                literal(slot.period_key, Date),
                literal(slot.due_at, timestamp),
                literal(slot.expires_at, timestamp),
                literal(slot.due_at, timestamp),
            )
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.challenge_id == challenge_id,
                Membership.status == MembershipStatus.JOINED,
                Membership.joined_at <= slot.due_at,
                Membership.muted.is_(False),
                User.suspended_at.is_(None),
                User.unreachable_at.is_(None),
            )
        )
        if slot.kind != NoticeKind.CANCEL:
            recipients = recipients.where(User.reminders_enabled.is_(True))
        statement = (
            insert(NotificationOutbox)
            .from_select(
                ["membership_id", "kind", "period_key", "due_at", "expires_at", "next_attempt_at"],
                recipients,
            )
            .on_conflict_do_nothing(constraint="uq_notification_slot")
            .returning(NotificationOutbox.id)
        )
        return len((await self._session.scalars(statement)).all())

    async def claim_next(self, now: datetime) -> Claim | None:
        expired_claim = and_(
            NotificationOutbox.status == OutboxStatus.CLAIMED,
            NotificationOutbox.claim_until <= now,
        )
        pending = NotificationOutbox.status == OutboxStatus.PENDING
        available = or_(pending, expired_claim)
        await self._session.execute(
            update(NotificationOutbox)
            .where(available, NotificationOutbox.expires_at <= now)
            .values(
                status=OutboxStatus.EXPIRED,
                claim_token=None,
                claim_until=None,
                sanitized_error=DeliveryIssue.OUTSIDE_WINDOW.value,
            )
        )
        await self._session.execute(
            update(NotificationOutbox)
            .where(available, NotificationOutbox.attempts >= MAX_ATTEMPTS)
            .values(
                status=OutboxStatus.FAILED,
                claim_token=None,
                claim_until=None,
                sanitized_error=DeliveryIssue.RETRIES_EXHAUSTED.value,
            )
        )
        query = (
            select(NotificationOutbox)
            .where(
                or_(and_(pending, NotificationOutbox.next_attempt_at <= now), expired_claim),
                NotificationOutbox.expires_at > now,
                NotificationOutbox.attempts < MAX_ATTEMPTS,
            )
            .order_by(NotificationOutbox.next_attempt_at, NotificationOutbox.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        row = await self._session.scalar(query)
        if row is None:
            return None
        token = uuid4()
        row.status = OutboxStatus.CLAIMED
        row.claim_token = token
        row.claim_until = now + CLAIM_DURATION
        row.attempts += 1
        return Claim(row.id, token, row.attempts)

    async def recipient(self, claim: Claim, now: datetime) -> Recipient | None:
        query = (
            select(NotificationOutbox, Membership, User, Challenge)
            .join(Membership, Membership.id == NotificationOutbox.membership_id)
            .join(User, User.id == Membership.user_id)
            .join(Challenge, Challenge.id == Membership.challenge_id)
            .where(
                NotificationOutbox.id == claim.id,
                NotificationOutbox.claim_token == claim.token,
                NotificationOutbox.status == OutboxStatus.CLAIMED,
                NotificationOutbox.claim_until > now,
            )
        )
        row = (await self._session.execute(query)).one_or_none()
        return Recipient(*row) if row else None

    async def finish(
        self,
        claim: Claim,
        status: OutboxStatus,
        now: datetime,
        *,
        issue: DeliveryIssue | None = None,
        next_attempt: datetime | None = None,
    ) -> bool:
        query = (
            update(NotificationOutbox)
            .where(
                NotificationOutbox.id == claim.id,
                NotificationOutbox.claim_token == claim.token,
                NotificationOutbox.status == OutboxStatus.CLAIMED,
            )
            .values(
                status=status,
                claim_token=None,
                claim_until=None,
                sent_at=now if status == OutboxStatus.SENT else None,
                next_attempt_at=next_attempt or now,
                sanitized_error=issue.value if issue else None,
            )
            .returning(NotificationOutbox.id)
        )
        return await self._session.scalar(query) is not None

    async def mark_unreachable(self, user_id: int, now: datetime, attempted_at: datetime) -> None:
        # A newer /start must take precedence over the transport failure.
        await self._session.execute(
            update(User)
            .where(User.id == user_id, User.updated_at <= attempted_at)
            .values(unreachable_at=now)
        )

    async def user(self, user_id: int) -> User:
        user = await self._session.get(User, user_id)
        assert user is not None
        return user
