from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_ACTIVITIES = 10
MAX_AMOUNT = 1_000_000
MAX_CAPACITY = 500


class ChallengeStatus(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    CANCELLED = "CANCELLED"


class Lifecycle(StrEnum):
    DRAFT = "draft"
    REGISTRATION = "registration"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Frequency(StrEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"


class ChallengeField(StrEnum):
    NAME = "name"
    DESCRIPTION = "description"
    START_DATE = "start_date"
    END_DATE = "end_date"
    TIMEZONE = "timezone"
    CAPACITY = "capacity"


class ActivityField(StrEnum):
    NAME = "name"
    DESCRIPTION = "description"
    UNIT = "unit"
    FREQUENCY = "frequency"
    TARGET = "target"
    QUICK_AMOUNTS = "quick_amounts"


class ChallengeAction(StrEnum):
    PUBLISH = "publish"
    CANCEL = "cancel"
    DELETE = "delete"
    ROTATE = "rotate"
    REMOVE_ACTIVITY = "remove"


class ChallengeErrorReason(StrEnum):
    NOT_FOUND = "not_found"
    ACTIVITY_NOT_FOUND = "activity_not_found"
    DRAFT_ONLY = "draft_only"
    INVALID_NAME = "invalid_name"
    INVALID_DESCRIPTION = "invalid_description"
    INVALID_DATE = "invalid_date"
    INVALID_RANGE = "invalid_range"
    INVALID_TIMEZONE = "invalid_timezone"
    INVALID_CAPACITY = "invalid_capacity"
    INVALID_ACTIVITY_NAME = "invalid_activity_name"
    INVALID_ACTIVITY_DESCRIPTION = "invalid_activity_description"
    INVALID_UNIT = "invalid_unit"
    INVALID_FREQUENCY = "invalid_frequency"
    INVALID_TARGET = "invalid_target"
    INVALID_PRESETS = "invalid_presets"
    DUPLICATE_ACTIVITY = "duplicate_activity"
    MAX_ACTIVITIES = "max_activities"
    INCOMPLETE = "incomplete"
    FUTURE_START = "future_start"
    CANNOT_CANCEL = "cannot_cancel"
    REGISTRATION_ONLY = "registration_only"
    CAPACITY_INCREASE_ONLY = "capacity_increase_only"
    STALE = "stale"


class ChallengeError(Exception):
    def __init__(self, reason: ChallengeErrorReason) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ChallengeSummary:
    id: int
    name: str
    lifecycle: Lifecycle
    start_date: date | None
    end_date: date | None
    timezone: str


@dataclass(frozen=True, slots=True)
class ActivityDetails:
    id: int
    name: str
    description: str | None
    unit: str
    frequency: Frequency
    target: int
    quick_amounts: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ChallengeDetails:
    summary: ChallengeSummary
    description: str | None
    capacity: int | None
    code: str | None
    revision: int
    activities: tuple[ActivityDetails, ...]

    def activity(self, activity_id: int) -> ActivityDetails:
        for activity in self.activities:
            if activity.id == activity_id:
                return activity
        raise ChallengeError(ChallengeErrorReason.ACTIVITY_NOT_FOUND)


@dataclass(frozen=True, slots=True)
class Publication:
    challenge: ChallengeDetails
    access_code: str = field(repr=False)


def effective_lifecycle(
    status: ChallengeStatus, start: date | None, end: date | None, timezone: str, now: datetime
) -> Lifecycle:
    if status == ChallengeStatus.DRAFT:
        return Lifecycle.DRAFT
    if status == ChallengeStatus.CANCELLED:
        return Lifecycle.CANCELLED
    if start is None or end is None:
        raise ValueError("A published challenge must have start and end dates")
    today = now.astimezone(ZoneInfo(timezone)).date()
    if today < start:
        return Lifecycle.REGISTRATION
    if today <= end:
        return Lifecycle.ACTIVE
    return Lifecycle.COMPLETED


def validate_dates(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and not 0 <= (end - start).days < 366:
        raise ChallengeError(ChallengeErrorReason.INVALID_RANGE)


def parse_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ChallengeError(ChallengeErrorReason.INVALID_DATE) from None
    if value != parsed.isoformat() or parsed == date.max:
        raise ChallengeError(ChallengeErrorReason.INVALID_DATE)
    return parsed


def _text(
    value: str, limit: int, error: ChallengeErrorReason, *, optional: bool = False
) -> str | None:
    if len(value) > limit or "\x00" in value or (not optional and not value):
        raise ChallengeError(error)
    return value or None


def _integer(value: str, limit: int, error: ChallengeErrorReason) -> int:
    if not value.isascii() or not value.isdecimal() or len(value) > len(str(limit)):
        raise ChallengeError(error)
    result = int(value)
    if not 1 <= result <= limit:
        raise ChallengeError(error)
    return result


def parse_challenge_field(kind: ChallengeField, value: str) -> str | date | int | None:
    value = value.strip()
    match kind:
        case ChallengeField.NAME:
            return _text(value, 80, ChallengeErrorReason.INVALID_NAME)
        case ChallengeField.DESCRIPTION:
            return _text(value, 1000, ChallengeErrorReason.INVALID_DESCRIPTION, optional=True)
        case ChallengeField.START_DATE | ChallengeField.END_DATE:
            return parse_date(value)
        case ChallengeField.TIMEZONE:
            try:
                ZoneInfo(value)
            except (ValueError, ZoneInfoNotFoundError, UnicodeError):
                raise ChallengeError(ChallengeErrorReason.INVALID_TIMEZONE) from None
            return value
        case ChallengeField.CAPACITY:
            return _integer(value, MAX_CAPACITY, ChallengeErrorReason.INVALID_CAPACITY)


def parse_activity_field(
    kind: ActivityField, value: str
) -> str | Frequency | int | list[int] | None:
    value = value.strip()
    match kind:
        case ActivityField.NAME:
            return _text(value, 60, ChallengeErrorReason.INVALID_ACTIVITY_NAME)
        case ActivityField.DESCRIPTION:
            return _text(
                value, 500, ChallengeErrorReason.INVALID_ACTIVITY_DESCRIPTION, optional=True
            )
        case ActivityField.UNIT:
            return _text(value, 30, ChallengeErrorReason.INVALID_UNIT)
        case ActivityField.FREQUENCY:
            try:
                return Frequency(value.upper())
            except ValueError:
                raise ChallengeError(ChallengeErrorReason.INVALID_FREQUENCY) from None
        case ActivityField.TARGET:
            return _integer(value, MAX_AMOUNT, ChallengeErrorReason.INVALID_TARGET)
        case ActivityField.QUICK_AMOUNTS:
            items = value.split(",")
            if not 1 <= len(items) <= 4:
                raise ChallengeError(ChallengeErrorReason.INVALID_PRESETS)
            amounts = [
                _integer(item.strip(), MAX_AMOUNT, ChallengeErrorReason.INVALID_PRESETS)
                for item in items
            ]
            if len(set(amounts)) != len(amounts):
                raise ChallengeError(ChallengeErrorReason.INVALID_PRESETS)
            return amounts


def parse_activity(values: Mapping[ActivityField, str]) -> ActivityDetails:
    if any(kind not in values for kind in ActivityField):
        raise ChallengeError(ChallengeErrorReason.INCOMPLETE)
    name = parse_activity_field(ActivityField.NAME, values[ActivityField.NAME])
    description = parse_activity_field(ActivityField.DESCRIPTION, values[ActivityField.DESCRIPTION])
    unit = parse_activity_field(ActivityField.UNIT, values[ActivityField.UNIT])
    frequency = parse_activity_field(ActivityField.FREQUENCY, values[ActivityField.FREQUENCY])
    target = parse_activity_field(ActivityField.TARGET, values[ActivityField.TARGET])
    amounts = parse_activity_field(ActivityField.QUICK_AMOUNTS, values[ActivityField.QUICK_AMOUNTS])
    assert isinstance(name, str) and (description is None or isinstance(description, str))
    assert isinstance(unit, str) and isinstance(frequency, Frequency) and isinstance(target, int)
    assert isinstance(amounts, list)
    return ActivityDetails(0, name, description, unit, frequency, target, tuple(amounts))
