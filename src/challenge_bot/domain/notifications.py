from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Protocol
from zoneinfo import ZoneInfo

from challenge_bot.domain.challenges import ChallengeStatus, Frequency
from challenge_bot.domain.periods import period_containing
from challenge_bot.domain.stats import Completion, Goal, PersonalTotal, TeamTotal

REMINDER_GRACE = timedelta(hours=2)
NOTICE_GRACE = timedelta(hours=24)
CLAIM_DURATION = timedelta(minutes=2)
MAX_ATTEMPTS = 5


class NoticeKind(StrEnum):
    NOON = "NOON"
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    START = "START"
    FINAL = "FINAL"
    CANCEL = "CANCEL"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    CLAIMED = "CLAIMED"
    SENT = "SENT"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class DeliveryIssue(StrEnum):
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    TEMPORARY = "temporary"
    PERMANENT = "permanent"
    INELIGIBLE = "ineligible"
    GOALS_MET = "goals_met"
    OUTSIDE_WINDOW = "outside_window"
    RETRIES_EXHAUSTED = "retries_exhausted"


class DeliveryError(Exception):
    def __init__(self, issue: DeliveryIssue, retry_after: int = 0) -> None:
        super().__init__(issue)
        self.issue = issue
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class Slot:
    kind: NoticeKind
    period_key: date
    due_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class DeliveryRow:
    goal: Goal
    personal: PersonalTotal | None = None
    team: TeamTotal | None = None
    completion: Completion | None = None


@dataclass(frozen=True, slots=True)
class Notice:
    telegram_id: int
    challenge_id: int
    challenge_name: str
    kind: NoticeKind
    period_key: date
    activity_rows: tuple[DeliveryRow, ...] = ()


class NotificationTransport(Protocol):
    async def send(self, notice: Notice) -> None: ...


def scheduled_slots(
    status: ChallengeStatus,
    start: date,
    end: date,
    timezone: str,
    cancelled_at: datetime | None,
    now: datetime,
) -> tuple[Slot, ...]:
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    slots = []

    def add(kind: NoticeKind, key: date, due: datetime, grace: timedelta) -> None:
        expires = due + grace
        if due <= now < expires:
            slots.append(Slot(kind, key, due, expires))

    def local(day: date, hour: int) -> datetime:
        return datetime.combine(day, time(hour), zone).astimezone(UTC)

    if status == ChallengeStatus.CANCELLED and cancelled_at is not None:
        add(NoticeKind.CANCEL, cancelled_at.astimezone(zone).date(), cancelled_at, NOTICE_GRACE)
    elif status == ChallengeStatus.PUBLISHED:
        if start <= today <= end:
            add(NoticeKind.START, start, local(start, 0), NOTICE_GRACE)
            add(NoticeKind.NOON, today, local(today, 12), REMINDER_GRACE)
            add(NoticeKind.DAILY, today, local(today, 20), REMINDER_GRACE)
            if today.weekday() == 6:
                weekly = period_containing(start, end, Frequency.WEEKLY, today)
                add(NoticeKind.WEEKLY, weekly.start, local(today, 20), REMINDER_GRACE)
            if today.day == 1 and today > start:
                previous_month = (today - timedelta(days=1)).replace(day=1)
                add(NoticeKind.MONTHLY, previous_month, local(today, 9), REMINDER_GRACE)
        if today > end:
            add(NoticeKind.FINAL, end, local(end + timedelta(days=1), 9), NOTICE_GRACE)
    return tuple(slots)
