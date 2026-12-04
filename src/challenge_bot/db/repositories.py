from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import User


class UsersRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, *, telegram_id: int, username: str | None, display_name: str) -> None:
        statement = insert(User).values(
            telegram_id=telegram_id,
            username=username,
            display_name=display_name,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                constraint="uq_users_telegram_id",
                set_={
                    "username": statement.excluded.username,
                    "display_name": statement.excluded.display_name,
                    "updated_at": func.now(),
                },
            )
        )
