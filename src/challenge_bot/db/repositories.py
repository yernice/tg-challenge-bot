from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import AuditEvent, User


class UsersRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, *, telegram_id: int, username: str | None, display_name: str) -> User:
        statement = insert(User).values(
            telegram_id=telegram_id,
            username=username,
            display_name=display_name,
        )
        result = await self._session.scalars(
            statement.on_conflict_do_update(
                constraint="uq_users_telegram_id",
                set_={
                    "username": statement.excluded.username,
                    "display_name": statement.excluded.display_name,
                    "updated_at": func.now(),
                },
                where=User.suspended_at.is_(None),
            ).returning(User)
        )
        user = result.one_or_none()
        if user is not None:
            return user
        # PostgreSQL locks the conflicting row even when the update is skipped.
        return (
            await self._session.scalars(select(User).where(User.telegram_id == telegram_id))
        ).one()

    async def get(self, telegram_id: int) -> User | None:
        return await self._session.scalar(select(User).where(User.telegram_id == telegram_id))

    async def lock_users(self, actor_id: int, target_id: int) -> dict[int, User]:
        query = (
            select(User)
            .where(User.telegram_id.in_((actor_id, target_id)))
            .order_by(User.telegram_id)
            .with_for_update()
        )
        return {user.telegram_id: user for user in await self._session.scalars(query)}

    async def page(self, *, offset: int, limit: int) -> list[User]:
        return list(
            await self._session.scalars(select(User).order_by(User.id).offset(offset).limit(limit))
        )


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def record_user_change(
        self, *, actor_user_id: int, target_user_id: int, action: str, created_at: datetime
    ) -> None:
        self._session.add(
            AuditEvent(
                actor_user_id=actor_user_id,
                target_id=target_user_id,
                target_type="user",
                action=action,
                created_at=created_at,
            )
        )
