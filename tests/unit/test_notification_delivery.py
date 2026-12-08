import asyncio
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.methods import SendMessage

from challenge_bot.bot.callbacks import ProgressPanel
from challenge_bot.bot.notification_transport import TelegramNotificationTransport
from challenge_bot.domain.challenges import Frequency
from challenge_bot.domain.notifications import (
    DeliveryError,
    DeliveryIssue,
    DeliveryRow,
    Notice,
    NoticeKind,
)
from challenge_bot.domain.stats import Goal, PersonalTotal, TeamTotal
from challenge_bot.services.notifications import DeliveryResult, NotificationService
from challenge_bot.workers.reminders import ReminderWorker

METHOD = SendMessage(chat_id=1, text="fixture")
DAY = date(2030, 1, 6)
GOAL = Goal(1, "Read", "pages", Frequency.DAILY, 100)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "title", "show_team"),
    [
        (NoticeKind.DAILY, "Daily progress reminder", False),
        (NoticeKind.DAILY, "Daily progress reminder", True),
        (NoticeKind.NOON, "Noon progress reminder", False),
    ],
)
async def test_adapter_sends_private_reminder_and_only_credited_team_total(
    kind: NoticeKind, title: str, show_team: bool
) -> None:
    bot = AsyncMock(spec=Bot)
    team = TeamTotal(3, 300, 900, 150, 1) if show_team else None
    notice = Notice(
        11,
        12,
        "Reading",
        kind,
        DAY,
        (DeliveryRow(GOAL, personal=PersonalTotal(50, 100), team=team),),
    )
    await TelegramNotificationTransport(bot).send(notice)
    bot.send_message.assert_awaited_once()
    actor, text = bot.send_message.await_args.args
    assert actor == 11
    assert text.splitlines()[0] == f"{title} · Reading"
    assert "50/100 pages, 50 remaining" in text
    assert ("Team 150/300 credited" in text) is show_team
    assert "900" not in text
    assert bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][
        0
    ].callback_data == (ProgressPanel(challenge_id=12).pack())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "issue", "retry_after"),
    [
        (TelegramForbiddenError(METHOD, "private details"), DeliveryIssue.BLOCKED, 0),
        (TelegramRetryAfter(METHOD, "private details", 15), DeliveryIssue.RATE_LIMITED, 15),
        (TelegramNetworkError(METHOD, "private details"), DeliveryIssue.TEMPORARY, 0),
        (TelegramServerError(METHOD, "private details"), DeliveryIssue.TEMPORARY, 0),
        (TelegramBadRequest(METHOD, "private details"), DeliveryIssue.PERMANENT, 0),
    ],
)
async def test_adapter_sanitizes_api_failures(
    error: Exception,
    issue: DeliveryIssue,
    retry_after: int,
) -> None:
    bot = AsyncMock(spec=Bot)
    bot.send_message.side_effect = error
    with pytest.raises(DeliveryError) as caught:
        await TelegramNotificationTransport(bot).send(
            Notice(1, 2, "Reading", NoticeKind.CANCEL, DAY)
        )
    assert str(caught.value) == issue.value
    assert caught.value.retry_after == retry_after


@pytest.mark.asyncio
async def test_worker_rescans_during_rate_limit_and_resumes_delivery() -> None:
    stop = asyncio.Event()
    now = datetime(2030, 1, 6, tzinfo=UTC)
    retry_at = now + timedelta(seconds=30)
    notifications = AsyncMock(spec=NotificationService)
    notifications.deliver_next.side_effect = [DeliveryResult(pause_until=retry_at), None]
    worker = ReminderWorker(notifications, clock=lambda: now)
    await worker._tick(stop)
    now += timedelta(seconds=29)
    await worker._tick(stop)
    notifications.deliver_next.assert_awaited_once()
    now = retry_at
    await worker._tick(stop)
    assert notifications.schedule.await_count == 3
    assert notifications.deliver_next.await_count == 2


@pytest.mark.asyncio
async def test_worker_finishes_inflight_delivery_on_stop() -> None:
    stop, in_flight, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    notifications = AsyncMock(spec=NotificationService)

    async def deliver() -> DeliveryResult:
        in_flight.set()
        await finish.wait()
        return DeliveryResult()

    notifications.deliver_next.side_effect = deliver
    task = asyncio.create_task(ReminderWorker(notifications).run(stop))
    try:
        await asyncio.wait_for(in_flight.wait(), timeout=5)
        stop.set()
        assert not task.done()
    finally:
        stop.set()
        finish.set()
        await asyncio.wait_for(task, timeout=5)
    notifications.deliver_next.assert_awaited_once()
