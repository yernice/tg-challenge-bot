from datetime import datetime

from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from challenge_bot.db.models import Activity, AuditEvent, Challenge, User


class UsersRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, *, telegram_id: int, username: str | None, display_name: str) -> User:
        statement = insert(User).values(
            telegram_id=telegram_id,
            username=username,
            display_name=display_name,
        )
        active = User.suspended_at.is_(None)
        result = await self._session.scalars(
            statement.on_conflict_do_update(
                constraint="uq_users_telegram_id",
                set_={
                    "username": case((active, statement.excluded.username), else_=User.username),
                    "display_name": case(
                        (active, statement.excluded.display_name), else_=User.display_name
                    ),
                    "unreachable_at": None,
                    "updated_at": func.now(),
                },
                where=or_(active, User.unreachable_at.is_not(None)),
            ).returning(User)
        )
        user = result.one_or_none()
        if user is not None:
            return user
        # PostgreSQL locks the conflicting row even when the update is skipped.
        return (
            await self._session.scalars(select(User).where(User.telegram_id == telegram_id))
        ).one()

    async def get(self, telegram_id: int, *, lock: bool = False) -> User | None:
        query = select(User).where(User.telegram_id == telegram_id)
        return await self._session.scalar(query.with_for_update() if lock else query)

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


class ChallengesRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, challenge_id: int, *, lock: bool = False) -> Challenge | None:
        query = select(Challenge).where(Challenge.id == challenge_id)
        return await self._session.scalar(query.with_for_update() if lock else query)

    async def page(self, owner_id: int | None, offset: int, limit: int) -> list[Challenge]:
        query = select(Challenge).order_by(Challenge.id.desc()).offset(offset).limit(limit)
        if owner_id is not None:
            query = query.where(Challenge.owner_id == owner_id)
        return list(await self._session.scalars(query))

    async def activities(self, challenge_id: int) -> list[Activity]:
        query = (
            select(Activity)
            .where(Activity.challenge_id == challenge_id)
            .order_by(Activity.sort_order, Activity.id)
        )
        return list(await self._session.scalars(query))

    async def add(self, row: Challenge | Activity) -> None:
        self._session.add(row)
        await self._session.flush()

    async def delete_activity(self, activity: Activity) -> None:
        await self._session.delete(activity)

    async def delete_draft(self, challenge: Challenge) -> None:
        await self._session.execute(delete(Activity).where(Activity.challenge_id == challenge.id))
        await self._session.delete(challenge)
