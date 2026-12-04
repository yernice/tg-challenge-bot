from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.repositories import UsersRepository


class UserService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def register(self, *, telegram_id: int, username: str | None, display_name: str) -> None:
        async with self._sessions.begin() as session:
            await UsersRepository(session).upsert(
                telegram_id=telegram_id,
                username=username,
                display_name=display_name,
            )
