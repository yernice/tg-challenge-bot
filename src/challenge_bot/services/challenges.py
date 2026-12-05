import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import date, datetime
from secrets import choice
from string import ascii_letters, digits
from zoneinfo import ZoneInfo

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.models import Activity, Challenge
from challenge_bot.db.repositories import ChallengesRepository
from challenge_bot.domain.challenges import (
    MAX_ACTIVITIES,
    ActivityDetails,
    ActivityField,
    ChallengeAction,
    ChallengeDetails,
    ChallengeError,
    ChallengeErrorReason,
    ChallengeField,
    ChallengeStatus,
    ChallengeSummary,
    Lifecycle,
    Publication,
    effective_lifecycle,
    parse_activity,
    parse_activity_field,
    parse_challenge_field,
    parse_date,
    validate_dates,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.users import UserService, utc_now

PAGE_SIZE = 10


class ChallengeService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        users: UserService,
        default_timezone: str,
        *,
        clock: Callable[[], datetime] = utc_now,
        hasher: PasswordHasher | None = None,
    ) -> None:
        self._sessions = sessions
        self._users = users
        self.default_timezone = default_timezone
        self._clock = clock
        self._hasher = hasher if hasher is not None else PasswordHasher()

    async def create_draft(self, actor_id: int, name: str) -> ChallengeDetails:
        name_value = parse_challenge_field(ChallengeField.NAME, name)
        assert isinstance(name_value, str)
        now = self._clock()
        async with self._sessions.begin() as session:
            owner_id, _ = await self._users.authorize_actor(
                session, actor_id, Role.CHALLENGER, lock=True
            )
            challenge = Challenge(
                owner_id=owner_id,
                name=name_value,
                timezone=self.default_timezone,
                created_at=now,
                updated_at=now,
            )
            await ChallengesRepository(session).add(challenge)
            return self.describe(challenge, [], now)

    async def list_challenges(
        self, actor_id: int, *, all_owners: bool, page: int
    ) -> tuple[list[ChallengeSummary], bool]:
        async with self._sessions() as session:
            required = Role.MANAGER if all_owners else Role.CHALLENGER
            actor, _ = await self._users.authorize_actor(session, actor_id, required)
            challenges = await ChallengesRepository(session).page(
                None if all_owners else actor, page * PAGE_SIZE, PAGE_SIZE + 1
            )
            now = self._clock()
            return [self.summarize(row, now) for row in challenges[:PAGE_SIZE]], (
                len(challenges) > PAGE_SIZE
            )

    async def get_challenge(self, actor_id: int, challenge_id: int) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id) as (repository, challenge):
            return self.describe(
                challenge, await repository.activities(challenge_id), self._clock()
            )

    async def set_field(
        self, actor_id: int, challenge_id: int, kind: ChallengeField, value: str
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            now = self._clock()
            allow_increase = (
                kind == ChallengeField.CAPACITY
                and self.summarize(challenge, now).lifecycle == Lifecycle.REGISTRATION
            )
            if not allow_increase:
                self._require_draft(challenge)
            parsed = parse_challenge_field(kind, value)
            if allow_increase:
                assert isinstance(parsed, int) and challenge.capacity is not None
                if parsed <= challenge.capacity:
                    raise ChallengeError(ChallengeErrorReason.CAPACITY_INCREASE_ONLY)
            if kind == ChallengeField.START_DATE:
                assert isinstance(parsed, date)
                validate_dates(parsed, challenge.end_date)
            elif kind == ChallengeField.END_DATE:
                assert isinstance(parsed, date)
                validate_dates(challenge.start_date, parsed)
            setattr(challenge, kind.value, parsed)
            self._touch(challenge, now)
            return self.describe(challenge, await repository.activities(challenge_id), now)

    async def set_dates(
        self, actor_id: int, challenge_id: int, start: str, end: str
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_draft(challenge)
            start_date, end_date = parse_date(start.strip()), parse_date(end.strip())
            validate_dates(start_date, end_date)
            challenge.start_date, challenge.end_date = start_date, end_date
            now = self._clock()
            self._touch(challenge, now)
            return self.describe(challenge, await repository.activities(challenge_id), now)

    async def add_activity(
        self, actor_id: int, challenge_id: int, values: Mapping[ActivityField, str]
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_draft(challenge)
            rows = await repository.activities(challenge_id)
            if len(rows) >= MAX_ACTIVITIES:
                raise ChallengeError(ChallengeErrorReason.MAX_ACTIVITIES)
            spec = parse_activity(values)
            self._check_activity_name(rows, spec.name)
            activity = Activity(
                challenge_id=challenge_id,
                name=spec.name,
                normalized_name=spec.name.casefold(),
                description=spec.description,
                unit=spec.unit,
                frequency=spec.frequency,
                target=spec.target,
                quick_amounts=list(spec.quick_amounts),
                sort_order=rows[-1].sort_order + 1 if rows else 0,
            )
            await repository.add(activity)
            now = self._clock()
            self._touch(challenge, now)
            return self.describe(challenge, [*rows, activity], now)

    async def edit_activity(
        self, actor_id: int, challenge_id: int, activity_id: int, kind: ActivityField, value: str
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_draft(challenge)
            rows = await repository.activities(challenge_id)
            activity = self._find_activity(rows, activity_id)
            parsed = parse_activity_field(kind, value)
            if kind == ActivityField.NAME:
                assert isinstance(parsed, str)
                self._check_activity_name(rows, parsed, excluding=activity_id)
                activity.normalized_name = parsed.casefold()
            setattr(activity, kind.value, parsed)
            now = self._clock()
            self._touch(challenge, now)
            return self.describe(challenge, rows, now)

    async def remove_activity(
        self, actor_id: int, challenge_id: int, activity_id: int, revision: int
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_draft(challenge)
            self._require_revision(challenge, revision)
            rows = await repository.activities(challenge_id)
            activity = self._find_activity(rows, activity_id)
            await repository.delete_activity(activity)
            now = self._clock()
            self._touch(challenge, now)
            return self.describe(challenge, [row for row in rows if row.id != activity_id], now)

    async def preview_action(
        self, actor_id: int, challenge_id: int, action: ChallengeAction
    ) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id) as (repository, challenge):
            rows = await repository.activities(challenge_id)
            now = self._clock()
            self._validate_action(challenge, rows, action, now)
            return self.describe(challenge, rows, now)

    async def publish(
        self, actor_id: int, challenge_id: int, revision: int, *, rotate: bool = False
    ) -> Publication:
        action = ChallengeAction.ROTATE if rotate else ChallengeAction.PUBLISH
        preview = await self.preview_action(actor_id, challenge_id, action)
        if preview.revision != revision:
            raise ChallengeError(ChallengeErrorReason.STALE)
        access_code = "".join(choice(ascii_letters + digits) for _ in range(12))
        password_hash = await asyncio.to_thread(self._hasher.hash, access_code)

        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_revision(challenge, revision)
            rows = await repository.activities(challenge_id)
            now = self._clock()
            self._validate_action(challenge, rows, action, now)
            if not rotate:
                # A public identifier derived from the unique database ID.
                challenge.code = f"c{challenge.id:x}"
                challenge.status = ChallengeStatus.PUBLISHED
                challenge.published_at = now
            challenge.password_hash = password_hash
            challenge.password_version += 1
            self._touch(challenge, now)
            return Publication(self.describe(challenge, rows, now), access_code)

    async def cancel(self, actor_id: int, challenge_id: int, revision: int) -> ChallengeDetails:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_revision(challenge, revision)
            rows = await repository.activities(challenge_id)
            now = self._clock()
            self._validate_action(challenge, rows, ChallengeAction.CANCEL, now)
            challenge.status = ChallengeStatus.CANCELLED
            challenge.cancelled_at = now
            self._touch(challenge, now)
            return self.describe(challenge, rows, now)

    async def delete_draft(self, actor_id: int, challenge_id: int, revision: int) -> None:
        async with self._managed(actor_id, challenge_id, lock=True) as (repository, challenge):
            self._require_draft(challenge)
            self._require_revision(challenge, revision)
            await repository.delete_draft(challenge)

    @asynccontextmanager
    async def _managed(
        self, actor_id: int, challenge_id: int, *, lock: bool = False
    ) -> AsyncIterator[tuple[ChallengesRepository, Challenge]]:
        async with self._sessions.begin() as session:
            actor, role = await self._users.authorize_actor(
                session, actor_id, Role.CHALLENGER, lock=lock
            )
            repository = ChallengesRepository(session)
            challenge = await repository.get(challenge_id, lock=lock)
            if challenge is None or (challenge.owner_id != actor and role != Role.MANAGER):
                raise ChallengeError(ChallengeErrorReason.NOT_FOUND)
            yield repository, challenge

    @staticmethod
    def summarize(challenge: Challenge, now: datetime) -> ChallengeSummary:
        return ChallengeSummary(
            challenge.id,
            challenge.name,
            effective_lifecycle(
                challenge.status, challenge.start_date, challenge.end_date, challenge.timezone, now
            ),
            challenge.start_date,
            challenge.end_date,
            challenge.timezone,
        )

    @classmethod
    def describe(
        cls, challenge: Challenge, rows: list[Activity], now: datetime
    ) -> ChallengeDetails:
        activities = tuple(
            ActivityDetails(
                row.id,
                row.name,
                row.description,
                row.unit,
                row.frequency,
                row.target,
                tuple(row.quick_amounts),
            )
            for row in rows
        )
        return ChallengeDetails(
            cls.summarize(challenge, now),
            challenge.description,
            challenge.capacity,
            challenge.code,
            challenge.revision,
            activities,
        )

    @staticmethod
    def _touch(challenge: Challenge, now: datetime) -> None:
        challenge.revision += 1
        challenge.updated_at = now

    @staticmethod
    def _require_draft(challenge: Challenge) -> None:
        if challenge.status != ChallengeStatus.DRAFT:
            raise ChallengeError(ChallengeErrorReason.DRAFT_ONLY)

    @staticmethod
    def _require_revision(challenge: Challenge, revision: int) -> None:
        if challenge.revision != revision:
            raise ChallengeError(ChallengeErrorReason.STALE)

    @staticmethod
    def _find_activity(rows: list[Activity], activity_id: int) -> Activity:
        for row in rows:
            if row.id == activity_id:
                return row
        raise ChallengeError(ChallengeErrorReason.ACTIVITY_NOT_FOUND)

    @staticmethod
    def _check_activity_name(rows: list[Activity], name: str, *, excluding: int = 0) -> None:
        if any(row.normalized_name == name.casefold() and row.id != excluding for row in rows):
            raise ChallengeError(ChallengeErrorReason.DUPLICATE_ACTIVITY)

    def _validate_action(
        self, challenge: Challenge, rows: list[Activity], action: ChallengeAction, now: datetime
    ) -> None:
        match action:
            case ChallengeAction.PUBLISH:
                self._require_draft(challenge)
                if not (
                    challenge.start_date and challenge.end_date and challenge.capacity and rows
                ):
                    raise ChallengeError(ChallengeErrorReason.INCOMPLETE)
                validate_dates(challenge.start_date, challenge.end_date)
                if challenge.start_date <= now.astimezone(ZoneInfo(challenge.timezone)).date():
                    raise ChallengeError(ChallengeErrorReason.FUTURE_START)
            case ChallengeAction.CANCEL:
                if self.summarize(challenge, now).lifecycle not in (
                    Lifecycle.REGISTRATION,
                    Lifecycle.ACTIVE,
                ):
                    raise ChallengeError(ChallengeErrorReason.CANNOT_CANCEL)
            case ChallengeAction.ROTATE:
                if self.summarize(challenge, now).lifecycle != Lifecycle.REGISTRATION:
                    raise ChallengeError(ChallengeErrorReason.REGISTRATION_ONLY)
            case ChallengeAction.DELETE | ChallengeAction.REMOVE_ACTIVITY:
                self._require_draft(challenge)
