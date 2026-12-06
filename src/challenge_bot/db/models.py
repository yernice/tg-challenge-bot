from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import Integer

from challenge_bot.domain.challenges import ChallengeStatus, Frequency
from challenge_bot.domain.memberships import MembershipStatus
from challenge_bot.domain.notifications import NoticeKind, OutboxStatus


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("telegram_id", name="uq_users_telegram_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    is_challenger: Mapped[bool] = mapped_column(server_default=false())
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_enabled: Mapped[bool] = mapped_column(server_default=true())
    unreachable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_target", "target_type", "target_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str] = mapped_column(Text)
    target_id: Mapped[int] = mapped_column(BigInteger)
    details: Mapped[dict[str, str]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Challenge(Base):
    __tablename__ = "challenges"
    __table_args__ = (
        UniqueConstraint("code", name="uq_challenges_code"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="ck_challenges_name"),
        CheckConstraint("char_length(description) <= 1000", name="ck_challenges_description"),
        CheckConstraint("capacity BETWEEN 1 AND 500", name="ck_challenges_capacity"),
        CheckConstraint("end_date - start_date BETWEEN 0 AND 365", name="ck_challenges_dates"),
        CheckConstraint("password_version >= 0", name="ck_challenges_password_version"),
        CheckConstraint(
            "status = 'DRAFT' OR (start_date IS NOT NULL AND end_date IS NOT NULL "
            "AND capacity IS NOT NULL AND code IS NOT NULL AND password_hash IS NOT NULL "
            "AND password_version > 0 AND published_at IS NOT NULL)",
            name="ck_challenges_publication",
        ),
        CheckConstraint(
            "(status = 'CANCELLED') = (cancelled_at IS NOT NULL)",
            name="ck_challenges_cancelled_at",
        ),
        Index("ix_challenges_owner", "owner_id", "id"),
        Index("ix_challenges_status_start_date", "status", "start_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    code: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[date | None]
    end_date: Mapped[date | None]
    timezone: Mapped[str] = mapped_column(Text)
    capacity: Mapped[int | None]
    status: Mapped[ChallengeStatus] = mapped_column(
        Enum(ChallengeStatus, name="challenge_status", native_enum=False, create_constraint=True),
        server_default=ChallengeStatus.DRAFT.value,
    )
    password_hash: Mapped[str | None] = mapped_column(Text)
    password_version: Mapped[int] = mapped_column(server_default=text("0"))
    revision: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Activity(Base):
    __tablename__ = "activities"
    __table_args__ = (
        UniqueConstraint("challenge_id", "normalized_name", name="uq_activities_normalized_name"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 60", name="ck_activities_name"),
        CheckConstraint("char_length(description) <= 500", name="ck_activities_description"),
        CheckConstraint("char_length(unit) BETWEEN 1 AND 30", name="ck_activities_unit"),
        CheckConstraint("target BETWEEN 1 AND 1000000", name="ck_activities_target"),
        CheckConstraint(
            "cardinality(quick_amounts) BETWEEN 1 AND 4 AND 1 <= ALL (quick_amounts) "
            "AND 1000000 >= ALL (quick_amounts) AND array_position(quick_amounts, NULL) IS NULL",
            name="ck_activities_quick_amounts",
        ),
        CheckConstraint("sort_order >= 0", name="ck_activities_sort_order"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id"))
    name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(Text)
    frequency: Mapped[Frequency] = mapped_column(
        Enum(Frequency, name="activity_frequency", native_enum=False, create_constraint=True)
    )
    target: Mapped[int]
    quick_amounts: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    sort_order: Mapped[int]


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("challenge_id", "user_id", name="uq_memberships_challenge_user"),
        CheckConstraint("(status = 'JOINED') = (ended_at IS NULL)", name="ck_memberships_ended_at"),
        CheckConstraint("ended_at >= joined_at", name="ck_memberships_date_order"),
        CheckConstraint("char_length(removal_reason) <= 300", name="ck_memberships_reason"),
        CheckConstraint(
            "status = 'REMOVED' OR removal_reason IS NULL", name="ck_memberships_removed"
        ),
        Index("ix_memberships_challenge_status", "challenge_id", "status"),
        Index("ix_memberships_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[MembershipStatus] = mapped_column(
        Enum(MembershipStatus, name="membership_status", native_enum=False, create_constraint=True),
        server_default=MembershipStatus.JOINED.value,
    )
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    muted: Mapped[bool] = mapped_column(server_default=false())
    removal_reason: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class AccessAttempt(Base):
    __tablename__ = "access_attempts"
    __table_args__ = (
        Index("ix_access_attempts_user_time", "user_id", "attempted_at"),
        Index("ix_access_attempts_user_challenge_time", "user_id", "challenge_id", "attempted_at"),
        Index("ix_access_attempts_expiry", "attempted_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id"))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted: Mapped[bool] = mapped_column(server_default=false())


class ProgressEntry(Base):
    __tablename__ = "progress_entries"
    __table_args__ = (
        UniqueConstraint("source_key", name="uq_progress_entries_source_key"),
        CheckConstraint("amount BETWEEN 1 AND 1000000", name="ck_progress_entries_amount"),
        CheckConstraint("undone_at >= recorded_at", name="ck_progress_entries_undo_time"),
        Index(
            "ix_progress_entries_member_activity_period",
            "membership_id",
            "activity_id",
            "period_start",
            postgresql_where=text("undone_at IS NULL"),
        ),
        Index("ix_progress_entries_member_recorded", "membership_id", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    membership_id: Mapped[int] = mapped_column(ForeignKey("memberships.id"))
    activity_id: Mapped[int] = mapped_column(ForeignKey("activities.id"))
    amount: Mapped[int]
    period_start: Mapped[date]
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_key: Mapped[str] = mapped_column(Text)


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        UniqueConstraint("membership_id", "kind", "period_key", name="uq_notification_slot"),
        CheckConstraint("attempts >= 0", name="ck_notification_attempts"),
        CheckConstraint("expires_at > due_at", name="ck_notification_expiry"),
        CheckConstraint(
            "(status = 'CLAIMED' AND claim_token IS NOT NULL AND claim_until IS NOT NULL) OR "
            "(status <> 'CLAIMED' AND claim_token IS NULL AND claim_until IS NULL)",
            name="ck_notification_claim",
        ),
        CheckConstraint("(status = 'SENT') = (sent_at IS NOT NULL)", name="ck_notification_sent"),
        Index("ix_notification_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_notification_status_claim_until", "status", "claim_until"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    membership_id: Mapped[int] = mapped_column(ForeignKey("memberships.id"))
    kind: Mapped[NoticeKind] = mapped_column(
        Enum(NoticeKind, name="notification_kind", native_enum=False, create_constraint=True)
    )
    period_key: Mapped[date]
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[OutboxStatus] = mapped_column(
        Enum(OutboxStatus, name="notification_status", native_enum=False, create_constraint=True),
        server_default=OutboxStatus.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None] = mapped_column(Uuid())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sanitized_error: Mapped[str | None] = mapped_column(Text)
