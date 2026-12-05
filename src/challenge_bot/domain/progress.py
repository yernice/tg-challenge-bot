from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from challenge_bot.domain.challenges import MAX_AMOUNT, ActivityDetails, ChallengeSummary
from challenge_bot.domain.periods import Period


class ProgressErrorReason(StrEnum):
    UNAVAILABLE = "progress_unavailable"
    INACTIVE = "progress_inactive"
    NOT_JOINED = "progress_not_joined"
    INVALID_AMOUNT = "progress_invalid_amount"
    STALE = "progress_stale"
    INVALID_PRESET = "progress_invalid_preset"
    RATE_LIMITED = "progress_rate_limited"
    INVALID_SOURCE = "progress_invalid_source"


class ProgressError(Exception):
    def __init__(self, reason: ProgressErrorReason) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ActivityProgress:
    challenge_id: int
    activity: ActivityDetails
    period: Period
    total: int

    @property
    def remaining(self) -> int:
        return max(0, self.activity.target - self.total)


@dataclass(frozen=True, slots=True)
class Dashboard:
    challenge: ChallengeSummary
    activities: tuple[ActivityProgress, ...]


@dataclass(frozen=True, slots=True)
class Entry:
    id: int
    activity_id: int
    amount: int
    period_start: date
    recorded_at: datetime
    undone_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProgressChange:
    entry: Entry
    progress: ActivityProgress
    changed: bool


@dataclass(frozen=True, slots=True)
class RecentEntry:
    entry: Entry
    activity_name: str


def parse_amount(text: str) -> int:
    value = text.strip()
    if not value.isascii() or not value.isdecimal():
        raise ProgressError(ProgressErrorReason.INVALID_AMOUNT)
    digits = value.lstrip("0")
    if not digits or len(digits) > len(str(MAX_AMOUNT)):
        raise ProgressError(ProgressErrorReason.INVALID_AMOUNT)
    amount = int(digits)
    if amount > MAX_AMOUNT:
        raise ProgressError(ProgressErrorReason.INVALID_AMOUNT)
    return amount
