import argparse
import asyncio
import logging

from aiogram import Bot, Dispatcher
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from challenge_bot.bot.notification_transport import TelegramNotificationTransport
from challenge_bot.bot.routers import create_router
from challenge_bot.config import Settings
from challenge_bot.db.session import create_engine, polling_lease, watch_polling_lease
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.notifications import NotificationService
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.stats import StatsService
from challenge_bot.services.users import UserService
from challenge_bot.workers.reminders import ReminderWorker

logger = logging.getLogger(__name__)


def migrate(connection: Connection) -> None:
    config = Config("alembic.ini")
    config.attributes.update(connection=connection, configure_logging=False)
    command.upgrade(config, "head")


async def run(settings: Settings, *, upgrade_schema: bool = False) -> None:
    engine = create_engine(settings)
    try:
        async with polling_lease(engine) as lease:
            logger.info("Connected to PostgreSQL and acquired the polling lock")
            if upgrade_schema:
                await lease.run_sync(migrate)
                logger.info("Database migrations are current")
            async with asyncio.TaskGroup() as tasks:
                watchdog = tasks.create_task(watch_polling_lease(lease))
                try:
                    await poll(settings, engine)
                finally:
                    watchdog.cancel()
    finally:
        await engine.dispose()


async def poll(settings: Settings, engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine)
    users = UserService(sessions, settings.manager_telegram_ids)
    challenges = ChallengeService(sessions, users, settings.default_timezone)
    memberships = MembershipService(sessions, users)
    progress = ProgressService(sessions, users)
    stats = StatsService(sessions, users)
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router())
    async with Bot(token=settings.bot_token.get_secret_value()) as bot:
        await bot.me()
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
                privacy_contact=settings.privacy_contact,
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
    logger.info("Bot polling and notification worker stopped")


class SafePollingLogs(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            record.msg = "Telegram polling request failed"
            record.args = ()
        record.exc_info = None
        record.exc_text = None
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Telegram challenge bot")
    parser.add_argument(
        "--migrate", action="store_true", help="apply database migrations before polling"
    )
    args = parser.parse_args()
    try:
        settings = Settings()
    except ValidationError as error:
        raise SystemExit(str(error)) from None

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("aiogram.event").disabled = True
    logging.getLogger("aiogram.dispatcher").addFilter(SafePollingLogs())
    try:
        asyncio.run(run(settings, upgrade_schema=args.migrate))
    except KeyboardInterrupt:
        logger.info("Bot stopped")
    except Exception as error:
        logger.error("Bot process failed (%s)", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
