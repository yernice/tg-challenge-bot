from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from challenge_bot.domain.challenges import ChallengeStatus
from challenge_bot.domain.notifications import NoticeKind, scheduled_slots

ZONE = "Asia/Almaty"
START = date(2030, 1, 2)
END = date(2030, 2, 6)


def local(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo(ZONE)).astimezone(UTC)


def test_daily_and_weekly_use_challenge_local_time_and_clip_first_week() -> None:
    due = local(date(2030, 1, 6), 20)
    assert due.hour == 15
    for now in (due - timedelta(seconds=1), due + timedelta(hours=2)):
        assert scheduled_slots(ChallengeStatus.PUBLISHED, START, END, ZONE, None, now) == ()

    slots = scheduled_slots(ChallengeStatus.PUBLISHED, START, END, ZONE, None, due)
    assert [(slot.kind, slot.period_key) for slot in slots] == [
        (NoticeKind.DAILY, date(2030, 1, 6)),
        (NoticeKind.WEEKLY, START),
    ]


def test_noon_has_a_separate_window_for_the_same_local_day() -> None:
    day = date(2030, 1, 6)
    due = local(day, 12)
    assert due.hour == 7

    for now in (due - timedelta(seconds=1), due + timedelta(hours=2)):
        assert scheduled_slots(ChallengeStatus.PUBLISHED, START, END, ZONE, None, now) == ()

    (slot,) = scheduled_slots(
        ChallengeStatus.PUBLISHED, START, END, ZONE, None, due + timedelta(minutes=59)
    )
    assert slot.kind == NoticeKind.NOON
    assert slot.period_key == day
    assert slot.due_at == due


def test_start_monthly_and_final_have_distinct_windows() -> None:
    def kinds(now: datetime, end: date = END) -> list[NoticeKind]:
        return [
            slot.kind
            for slot in scheduled_slots(ChallengeStatus.PUBLISHED, START, end, ZONE, None, now)
        ]

    start = local(START, 0)
    february = local(date(2030, 2, 1), 9)
    assert kinds(start - timedelta(seconds=1)) == []
    assert kinds(start) == [NoticeKind.START]
    assert kinds(start + timedelta(hours=24)) == []
    assert kinds(february) == [NoticeKind.MONTHLY]
    assert kinds(february, date(2030, 1, 31)) == [NoticeKind.FINAL]
    assert kinds(local(date(2030, 2, 7), 9)) == [NoticeKind.FINAL]
    assert kinds(local(date(2030, 2, 10), 20)) == []


def test_cancellation_replaces_all_other_slots() -> None:
    now = local(date(2030, 1, 6), 20)
    slots = scheduled_slots(ChallengeStatus.CANCELLED, START, END, ZONE, now, now)
    assert [slot.kind for slot in slots] == [NoticeKind.CANCEL]
    assert (
        scheduled_slots(ChallengeStatus.CANCELLED, START, END, ZONE, now, now + timedelta(hours=24))
        == ()
    )
