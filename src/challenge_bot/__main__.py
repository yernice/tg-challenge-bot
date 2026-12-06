import asyncio
import logging

from aiogram import Bot, Dispatcher
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from challenge_bot.bot.notification_transport import TelegramNotificationTransport
from challenge_bot.bot.routers import create_router
from challenge_bot.config import Settings
from challenge_bot.db.session import check_connection, create_engine
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.notifications import NotificationService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService
from challenge_bot.workers.reminders import ReminderWorker

logger = logging.getLogger(__name__)


async def run(settings: Settings) -> None:
    engine = create_engine(settings)
    try:
        await check_connection(engine)
        logger.info("Connected to PostgreSQL")

        sessions = async_sessionmaker(engine)
        users = UserService(sessions, settings.manager_telegram_ids)
        challenges = ChallengeService(sessions, users, settings.default_timezone)
        memberships = MembershipService(sessions, users)
        progress = ProgressService(sessions, users)
        stats = StatsService(sessions, users)
        dispatcher = Dispatcher()
        dispatcher.include_router(create_router())
        async with Bot(token=settings.bot_token.get_secret_value()) as bot:
            notifications = NotificationService(
                sessions, users, stats, TelegramNotificationTransport(bot)
            )
            stop_worker = asyncio.Event()
            worker = asyncio.create_task(ReminderWorker(notifications).run(stop_worker))
            polling = asyncio.create_task(
                dispatcher.start_polling(
                    bot,
                    users=users,
                    challenges=challenges,
                    memberships=memberships,
                    progress=progress,
                    stats=stats,
                    notifications=notifications,
                    close_bot_session=False,
                    handle_as_tasks=False,
                )
            )
            try:
                await asyncio.shield(polling)
            except asyncio.CancelledError:
                stop_worker.set()
                # On Windows Ctrl+C cancels the entry point. Let aiogram stop
                # polling before the Telegram session and database pool close.
                # Yield once so polling can start if interrupted immediately.
                await asyncio.sleep(0)
                if not polling.done():
                    await dispatcher.stop_polling()
                await polling
                raise
            finally:
                stop_worker.set()
                await worker
    finally:
        await engine.dispose()


def main() -> None:
    try:
        settings = Settings()
    except ValidationError as error:
        raise SystemExit(str(error)) from None

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        logger.info("Bot stopped")


if __name__ == "__main__":
    main()
