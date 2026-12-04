from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.models import User
from challenge_bot.db.repositories import AuditRepository, UsersRepository
from challenge_bot.domain.users import Role, RoleAction, UserError, UserErrorReason, UserProfile

PAGE_SIZE = 10


def utc_now() -> datetime:
    return datetime.now(UTC)


class UserService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        manager_ids: frozenset[int] = frozenset(),
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._manager_ids = manager_ids
        self._clock = clock

    async def register(
        self, *, telegram_id: int, username: str | None, display_name: str
    ) -> UserProfile:
        async with self._sessions.begin() as session:
            user = await UsersRepository(session).upsert(
                telegram_id=telegram_id,
                username=username,
                display_name=display_name,
            )
            return self._profile(user)

    async def get_profile(self, telegram_id: int) -> UserProfile:
        async with self._sessions() as session:
            return self._registered_profile(await UsersRepository(session).get(telegram_id))

    async def require_access(self, telegram_id: int, required_role: Role) -> None:
        self._authorize(await self.get_profile(telegram_id), required_role)

    async def authorize_actor(
        self, session: AsyncSession, telegram_id: int, required_role: Role, *, lock: bool = False
    ) -> tuple[int, Role]:
        user = self._require_target(
            await UsersRepository(session).get(telegram_id, lock=lock),
            UserErrorReason.REGISTRATION_REQUIRED,
        )
        profile = self._profile(user)
        self._authorize(profile, required_role)
        return user.id, profile.role

    async def list_users(self, actor_id: int, page: int) -> tuple[list[UserProfile], bool]:
        async with self._sessions() as session:
            repository = UsersRepository(session)
            await self._require_manager(repository, actor_id)
            users = await repository.page(offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1)
            return [self._profile(user) for user in users[:PAGE_SIZE]], len(users) > PAGE_SIZE

    async def get_managed_user(self, actor_id: int, target_id: int) -> UserProfile:
        async with self._sessions() as session:
            repository = UsersRepository(session)
            await self._require_manager(repository, actor_id)
            return self._profile(self._require_target(await repository.get(target_id)))

    async def preview_change(
        self, actor_id: int, target_id: int, action: RoleAction
    ) -> UserProfile:
        target = await self.get_managed_user(actor_id, target_id)
        self._check_action(target, action)
        return target

    async def apply_change(self, actor_id: int, target_id: int, action: RoleAction) -> UserProfile:
        if actor_id not in self._manager_ids:
            raise UserError(UserErrorReason.PERMISSION_DENIED)

        async with self._sessions.begin() as session:
            locked = await UsersRepository(session).lock_users(actor_id, target_id)
            actor = self._require_target(
                locked.get(actor_id), UserErrorReason.REGISTRATION_REQUIRED
            )
            self._authorize(self._profile(actor), Role.MANAGER)
            target = self._require_target(locked.get(target_id))
            self._check_action(self._profile(target), action)

            now = self._clock()
            if action in (RoleAction.GRANT, RoleAction.REVOKE):
                target.is_challenger = action == RoleAction.GRANT
            else:
                target.suspended_at = now if action == RoleAction.SUSPEND else None
            target.updated_at = now
            AuditRepository(session).record_user_change(
                actor_user_id=actor.id,
                target_user_id=target.id,
                action=action.value,
                created_at=now,
            )
            return self._profile(target)

    async def _require_manager(self, repository: UsersRepository, actor_id: int) -> None:
        self._authorize(self._registered_profile(await repository.get(actor_id)), Role.MANAGER)

    @staticmethod
    def _require_target(
        target: User | None, reason: UserErrorReason = UserErrorReason.USER_NOT_FOUND
    ) -> User:
        if target is None:
            raise UserError(reason)
        return target

    def _registered_profile(self, user: User | None) -> UserProfile:
        return self._profile(self._require_target(user, UserErrorReason.REGISTRATION_REQUIRED))

    @staticmethod
    def _authorize(profile: UserProfile, required_role: Role) -> None:
        if profile.is_suspended:
            raise UserError(UserErrorReason.SUSPENDED)
        if profile.role < required_role:
            raise UserError(UserErrorReason.PERMISSION_DENIED)

    @staticmethod
    def _check_action(target: UserProfile, action: RoleAction) -> None:
        if target.role == Role.MANAGER and action != RoleAction.UNSUSPEND:
            raise UserError(UserErrorReason.PROTECTED_MANAGER)
        if action not in target.available_actions:
            raise UserError(UserErrorReason.CHANGE_OUTDATED)

    def _profile(self, user: User) -> UserProfile:
        if user.telegram_id in self._manager_ids:
            role = Role.MANAGER
        elif user.is_challenger:
            role = Role.CHALLENGER
        else:
            role = Role.PARTICIPANT
        return UserProfile(
            telegram_id=user.telegram_id,
            username=user.username,
            display_name=user.display_name,
            role=role,
            is_suspended=user.suspended_at is not None,
        )
