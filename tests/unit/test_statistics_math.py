from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from challenge_bot.bot.callbacks import StatsHistory, StatsPanel
from challenge_bot.domain.challenges import Frequency
from challenge_bot.domain.stats import (
    CalendarMonth,
    StatsAudience,
    TeamTotal,
    cohort,
    forecast,
    periods,
    team_total,
)


def test_each_participant_is_capped_before_crediting_the_team() -> None:
    assert team_total(100, [150, 50]) == TeamTotal(2, 200, 200, 150, 1)
    assert team_total(100, [150, 50]).remaining == 50
    assert team_total(100, []) == TeamTotal(0, 0, 0, 0, 0)


def test_forecast_counts_clipped_week_end_and_only_the_current_remaining() -> None:
    start, end = date(2030, 1, 30), date(2030, 2, 6)
    schedule = periods(start, end, Frequency.WEEKLY)
    assert forecast(schedule, start, CalendarMonth(date(2030, 1, 1)), 100, 20) == 0
    assert forecast(schedule, date(2030, 2, 1), CalendarMonth(date(2030, 2, 1)), 100, 20) == 120
    clipped = periods(start, date(2030, 1, 31), Frequency.WEEKLY)
    assert forecast(clipped, start, CalendarMonth(date(2030, 1, 1)), 100, 20) == 20


def test_exit_at_midnight_does_not_create_eligibility_in_a_new_period() -> None:
    zone = ZoneInfo("Asia/Almaty")
    joined = datetime(2030, 1, 29, tzinfo=UTC)
    left = datetime(2030, 1, 30, 19, tzinfo=UTC)
    observed = datetime(2030, 2, 2, tzinfo=UTC)
    first, second = periods(date(2030, 1, 30), date(2030, 1, 31), Frequency.DAILY)
    assert cohort(first, zone, observed, [(1, joined, left)]) == (1,)
    assert cohort(second, zone, observed, [(1, joined, left)]) == ()


def test_report_callbacks_fit_telegram_at_maximum_sizes() -> None:
    large = 2**63 - 1
    callbacks = (
        StatsPanel(challenge_id=large, audience=StatsAudience.MEMBER, subject=large, month=3652059),
        StatsHistory(key=large, activity_id=large, audience=StatsAudience.OWNER, page=2147483647),
    )
    for callback in callbacks:
        payload = callback.pack()
        assert len(payload.encode("utf-8")) <= 64
        assert type(callback).unpack(payload) == callback
