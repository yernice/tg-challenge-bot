import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from challenge_bot.config import DatabaseSettings

logger = logging.getLogger(__name__)
POLLING_LOCK = 327_892_617


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        connect_args={"timeout": 10, "server_settings": {"timezone": "UTC"}},
        hide_parameters=True,
        pool_pre_ping=True,
    )


async def check_connection(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


@asynccontextmanager
async def polling_lease(
    engine: AsyncEngine, *, wait_seconds: float = 75
) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as connection:
        try:
            async with asyncio.timeout(wait_seconds):
                waiting = False
                while True:
                    acquired = await connection.scalar(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": POLLING_LOCK}
                    )
                    await connection.commit()
                    if acquired:
                        break
                    if not waiting:
                        logger.info("Waiting for the previous bot process to stop")
                        waiting = True
                    await asyncio.sleep(1)
            yield connection
        finally:
            # A pooled session would keep the advisory lock after being returned to the pool.
            await connection.invalidate()


async def watch_polling_lease(connection: AsyncConnection) -> None:
    while True:
        await asyncio.sleep(5)
        try:
            async with asyncio.timeout(5):
                await connection.execute(text("SELECT 1"))
                await connection.commit()
        except Exception:
            logger.error("Lost the PostgreSQL polling connection; stopping this bot process")
            raise
