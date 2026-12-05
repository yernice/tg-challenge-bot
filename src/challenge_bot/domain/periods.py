from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from challenge_bot.domain.challenges import Frequency


@dataclass(frozen=True, slots=True)
class Period:
    start: date
    end_exclusive: date


def current_period(
    start: date, end: date, timezone: str, frequency: Frequency, now: datetime
) -> Period | None:
    """Return the current local period clipped to the inclusive challenge dates."""
    today = now.astimezone(ZoneInfo(timezone)).date()
    if not start <= today <= end:
        return None
    return period_containing(start, end, frequency, today)


def period_containing(start: date, end: date, frequency: Frequency, today: date) -> Period:
    """Return the clipped period containing a date inside the challenge."""
    if frequency == Frequency.DAILY:
        return Period(today, today + timedelta(days=1))
    elapsed = min(today.weekday(), (today - start).days)
    remaining = min(7 - today.weekday(), (end - today).days + 1)
    return Period(today - timedelta(days=elapsed), today + timedelta(days=remaining))
