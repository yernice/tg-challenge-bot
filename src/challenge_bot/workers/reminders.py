import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from challenge_bot.services.notifications import NotificationService
from challenge_bot.services.users import utc_now

logger = logging.getLogger(__name__)
QUEUE_LAG_WARNING_SECONDS = 180


class ReminderWorker:
    def __init__(
        self,
        notifications: NotificationService,
        *,
        clock: Callable[[], datetime] = utc_now,
        interval: float = 60,
        send_interval: float = 0.25,
        batch_size: int = 60,
    ) -> None:
        self._notifications = notifications
        self._clock = clock
        self._interval = interval
        self._send_interval = send_interval
        self._batch_size = batch_size
        self._pause_until: datetime | None = None

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self._tick(stop)
                if not stop.is_set():
                    depth, lag = await self._notifications.queue_health()
                    level = logging.WARNING if lag >= QUEUE_LAG_WARNING_SECONDS else logging.INFO
                    logger.log(
                        level, "Reminder heartbeat queue_depth=%d oldest_due_seconds=%d", depth, lag
                    )
            except Exception as error:
                logger.warning("Notification worker will retry after %s", type(error).__name__)
            await _wait(stop, self._interval)

    async def _tick(self, stop: asyncio.Event) -> None:
        await self._notifications.schedule()
        if self._pause_until is not None and self._clock() < self._pause_until:
            return
        for _ in range(self._batch_size):
            if stop.is_set():
                break
            result = await self._notifications.deliver_next()
            if result is None:
                break
            if result.pause_until is not None:
                self._pause_until = result.pause_until
                break
            await _wait(stop, self._send_interval)


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    try:
        async with asyncio.timeout(seconds):
            await stop.wait()
    except TimeoutError:
        pass
