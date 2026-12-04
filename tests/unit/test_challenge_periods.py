from datetime import UTC, date, datetime

import pytest

from challenge_bot.domain.challenges import (
    ChallengeStatus,
    Frequency,
    Lifecycle,
    effective_lifecycle,
)
from challenge_bot.domain.periods import Period, current_period

START = date(2030, 1, 2)
END = date(2030, 1, 8)
ZONE = "Asia/Almaty"


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2030-01-01T18:59:59+00:00", Lifecycle.REGISTRATION),
        ("2030-01-01T19:00:00+00:00", Lifecycle.ACTIVE),
        ("2030-01-08T18:59:59+00:00", Lifecycle.ACTIVE),
        ("2030-01-08T19:00:00+00:00", Lifecycle.COMPLETED),
    ],
)
def test_lifecycle_uses_local_midnight(now: str, expected: Lifecycle) -> None:
    assert (
        effective_lifecycle(
            ChallengeStatus.PUBLISHED, START, END, ZONE, datetime.fromisoformat(now)
        )
        == expected
    )


def test_draft_and_cancellation_override_dates() -> None:
    now = datetime(2030, 1, 5, tzinfo=UTC)
    assert effective_lifecycle(ChallengeStatus.DRAFT, None, None, ZONE, now) == Lifecycle.DRAFT
    assert (
        effective_lifecycle(ChallengeStatus.CANCELLED, START, END, ZONE, now) == Lifecycle.CANCELLED
    )


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2030-01-01T18:59:59+00:00", None),
        ("2030-01-01T19:00:00+00:00", Period(START, date(2030, 1, 7))),
        ("2030-01-06T18:59:59+00:00", Period(START, date(2030, 1, 7))),
        ("2030-01-06T19:00:00+00:00", Period(date(2030, 1, 7), date(2030, 1, 9))),
        ("2030-01-08T19:00:00+00:00", None),
    ],
)
def test_weekly_period_clips_both_partial_weeks(now: str, expected: Period | None) -> None:
    assert (
        current_period(START, END, ZONE, Frequency.WEEKLY, datetime.fromisoformat(now)) == expected
    )


def test_daily_period_across_daylight_saving_change() -> None:
    start, end = date(2030, 3, 9), date(2030, 3, 13)
    now = datetime(2030, 3, 11, 3, 59, tzinfo=UTC)
    assert current_period(start, end, "America/New_York", Frequency.DAILY, now) == Period(
        date(2030, 3, 10), date(2030, 3, 11)
    )
