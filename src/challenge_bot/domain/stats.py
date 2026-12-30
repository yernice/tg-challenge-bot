from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from challenge_bot.domain.challenges import MAX_AMOUNT, ChallengeSummary, Frequency
from challenge_bot.domain.memberships import MembershipStatus
from challenge_bot.domain.periods import Period, period_containing

MIN_TEAM_SIZE = 3


class StatsAudience(StrEnum):
    PERSONAL = "p"
    TEAM = "t"
    OWNER = "o"
    MEMBER = "m"


class ReportScope(StrEnum):
    CURRENT = "c"
    MONTH = "m"
    CHALLENGE = "a"


class StatsErrorReason(StrEnum):
    UNAVAILABLE = "stats_unavailable"
    MONTH = "stats_month"


class StatsError(Exception):
    def __init__(self, reason: StatsErrorReason) -> None:
        super().__init__(reason)
        self.reason = reason


class PeriodStatus(StrEnum):
    OPEN = "Open"
    CLOSED = "Closed"
    INTERRUPTED = "Interrupted"


@dataclass(frozen=True, slots=True)
class Goal:
    id: int
    name: str
    unit: str
    frequency: Frequency
    target: int

    def minimum_per_period(self, period_count: int) -> int:
        # Existing cadence labels can contain an explicit minimum, such as "5 min".
        parts = self.unit.split(maxsplit=1)
        if parts and parts[0].isascii() and parts[0].isdecimal():
            minimum = int(parts[0])
            if 1 <= minimum <= MAX_AMOUNT:
                return minimum
        return (self.target + period_count - 1) // period_count


@dataclass(frozen=True, slots=True)
class PersonalTotal:
    amount: int
    target: int

    @property
    def remaining(self) -> int:
        return max(0, self.target - self.amount)


@dataclass(frozen=True, slots=True)
class TeamTotal:
    eligible: int
    goal: int
    raw: int
    credited: int
    completed: int

    @property
    def remaining(self) -> int:
        return self.goal - self.credited


@dataclass(frozen=True, slots=True)
class Completion:
    completed: int
    eligible: int


@dataclass(frozen=True, slots=True)
class CalendarMonth:
    first: date

    @property
    def last(self) -> date:
        return self.first.replace(day=monthrange(self.first.year, self.first.month)[1])

    def contains_end(self, period: Period) -> bool:
        return self.first <= period.end_exclusive - timedelta(days=1) <= self.last


@dataclass(frozen=True, slots=True)
class MonthSelection:
    month: CalendarMonth
    previous: date | None
    following: date | None


@dataclass(frozen=True, slots=True)
class LastActivity:
    name: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class ActivityStats:
    goal: Goal
    current: PersonalTotal | TeamTotal | None = None
    completion: Completion | None = None
    forecast: int | None = None
    challenge_total: PersonalTotal | TeamTotal | None = None


@dataclass(frozen=True, slots=True)
class Report:
    challenge: ChallengeSummary
    scope: ReportScope
    activities: tuple[ActivityStats, ...]
    month: MonthSelection | None
    forecast_month: CalendarMonth | None
    member_status: MembershipStatus | None = None
    member_name: str | None = None
    last_activity: LastActivity | None = None


@dataclass(frozen=True, slots=True)
class HistoryRow:
    period: Period
    status: PeriodStatus
    total: PersonalTotal | TeamTotal | None


@dataclass(frozen=True, slots=True)
class History:
    challenge: ChallengeSummary
    goal: Goal
    rows: tuple[HistoryRow, ...]
    has_next: bool
    member_name: str | None


def periods(start: date, end: date, frequency: Frequency) -> list[Period]:
    result = []
    day = start
    while day <= end:
        period = period_containing(start, end, frequency, day)
        result.append(period)
        day = period.end_exclusive
    return result


def period_bounds(period: Period, zone: ZoneInfo) -> tuple[datetime, datetime]:
    return (
        datetime.combine(period.start, time.min, tzinfo=zone).astimezone(UTC),
        datetime.combine(period.end_exclusive, time.min, tzinfo=zone).astimezone(UTC),
    )


def cohort(
    period: Period,
    zone: ZoneInfo,
    observed_at: datetime,
    participation: Iterable[tuple[int, datetime, datetime | None]],
) -> tuple[int, ...]:
    start, scheduled_end = period_bounds(period, zone)
    end = min(scheduled_end, observed_at)
    return tuple(
        member_id
        for member_id, joined_at, ended_at in participation
        if max(start, joined_at) < min(end, ended_at or end)
    )


def team_total(target: int, amounts: Iterable[int]) -> TeamTotal:
    raw = credited = completed = eligible = 0
    for amount in amounts:
        eligible += 1
        raw += amount
        credited += min(amount, target)
        completed += amount >= target
    return TeamTotal(eligible, eligible * target, raw, credited, completed)


def forecast(
    schedule: Iterable[Period], today: date, month: CalendarMonth, goal: int, current_remaining: int
) -> int:
    return sum(
        current_remaining if period.start <= today else goal
        for period in schedule
        if today < period.end_exclusive and month.contains_end(period)
    )


def choose_month(start: date, end: date, today: date, requested: date | None) -> MonthSelection:
    first = start.replace(day=1)
    latest = min(end, max(start, today)).replace(day=1)
    selected = requested or latest
    if selected.day != 1 or not first <= selected <= latest:
        raise StatsError(StatsErrorReason.MONTH)
    month = CalendarMonth(selected)
    return MonthSelection(
        month,
        (selected - timedelta(days=1)).replace(day=1) if selected > first else None,
        month.last + timedelta(days=1) if selected < latest else None,
    )
