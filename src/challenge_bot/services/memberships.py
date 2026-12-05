import asyncio
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.enrollment import EnrollmentRepository
from challenge_bot.db.models import Challenge, Membership, User
from challenge_bot.db.repositories import ChallengesRepository
from challenge_bot.domain.challenges import ChallengeStatus, ChallengeSummary, Lifecycle
from challenge_bot.domain.memberships import (
    DiscoveryResult,
    EnrollmentDetails,
    EnrollmentError,
    EnrollmentErrorReason,
    MembershipInfo,
    MembershipStatus,
    MembershipTab,
    ParticipantEntry,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.users import UserService, utc_now

PAGE_SIZE = 10
ATTEMPT_WINDOW = timedelta(minutes=15)
MAX_CHALLENGE_FAILURES = 5
MAX_USER_FAILURES = 15


@dataclass(frozen=True, slots=True)
class AccessTicket:
    id: int
    version: int
    password_hash: str = field(repr=False)


class MembershipService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        users: UserService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._users = users
        self._clock = clock
        self._hasher = PasswordHasher()

    async def search(self, actor: int, query: str, page: int) -> tuple[list[DiscoveryResult], bool]:
        query = query.strip()
        if not 1 <= len(query) <= 80 or "\x00" in query:
            raise EnrollmentError(EnrollmentErrorReason.INVALID_QUERY)
        async with self._sessions() as session:
            await self._users.authorize_actor(session, actor, Role.PARTICIPANT)
            now = self._clock()
            rows = await EnrollmentRepository(session).search(
                query, now, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
            )
            results = []
            for challenge, count in rows[:PAGE_SIZE]:
                assert challenge.code is not None and challenge.capacity is not None
                results.append(
                    DiscoveryResult(
                        ChallengeService.summarize(challenge, now),
                        challenge.code,
                        challenge.capacity,
                        count,
                    )
                )
            return results, len(rows) > PAGE_SIZE

    async def my_challenges(
        self, actor: int, tab: MembershipTab, page: int
    ) -> tuple[list[ChallengeSummary], bool]:
        async with self._sessions() as session:
            user_id, _ = await self._users.authorize_actor(session, actor, Role.PARTICIPANT)
            now = self._clock()
            rows = await EnrollmentRepository(session).own_page(
                user_id, tab, now, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
            )
            return (
                [ChallengeService.summarize(challenge, now) for challenge in rows[:PAGE_SIZE]],
                len(rows) > PAGE_SIZE,
            )

    async def details(
        self, actor: int, *, challenge_id: int | None = None, code: str | None = None
    ) -> EnrollmentDetails:
        async with self._sessions() as session:
            user_id, _ = await self._users.authorize_actor(session, actor, Role.PARTICIPANT)
            enrollment, challenges = EnrollmentRepository(session), ChallengesRepository(session)
            if code is not None:
                challenge = await enrollment.by_code(code)
            else:
                assert challenge_id is not None
                challenge = await challenges.get(challenge_id)
            challenge = _published(challenge)
            member = await enrollment.member_for_user(challenge.id, user_id)
            now = self._clock()
            if member is None and self._lifecycle(challenge, now) != Lifecycle.REGISTRATION:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            return EnrollmentDetails(
                ChallengeService.describe(
                    challenge, await challenges.activities(challenge.id), now
                ),
                await enrollment.joined_count(challenge.id),
                _member_info(member) if member else None,
            )

    async def join_offer(self, actor: int, challenge_id: int, version: int | None = None) -> int:
        async with self._sessions() as session:
            user_id, _ = await self._users.authorize_actor(session, actor, Role.PARTICIPANT)
            challenge = _published(await ChallengesRepository(session).get(challenge_id))
            enrollment = EnrollmentRepository(session)
            member = await enrollment.member_for_user(challenge_id, user_id)
            if member is not None and member.status == MembershipStatus.JOINED:
                raise EnrollmentError(EnrollmentErrorReason.STALE)
            await self._check_joinable(enrollment, challenge, member, self._clock())
            self._check_version(challenge, version)
            return challenge.password_version

    async def join(
        self, actor: int, challenge_id: int, access_code: str, *, version: int | None = None
    ) -> MembershipInfo:
        ticket = await self._reserve(actor, challenge_id, version)
        if isinstance(ticket, MembershipInfo):
            return ticket
        code = access_code.strip()
        if not re.fullmatch(r"[A-Za-z0-9]{12}", code) or not await self._matches(ticket, code):
            raise EnrollmentError(EnrollmentErrorReason.CODE)
        result = await self._finish_join(actor, challenge_id, ticket)
        if isinstance(result, EnrollmentError):
            raise result
        return result

    async def _reserve(
        self, actor: int, challenge_id: int, version: int | None
    ) -> AccessTicket | MembershipInfo:
        async with self._sessions.begin() as session:
            # One user row serializes the global limit across all of their challenges.
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=True
            )
            challenge = _published(await ChallengesRepository(session).get(challenge_id))
            enrollment = EnrollmentRepository(session)
            member = await enrollment.member_for_user(challenge_id, user_id)
            if member is not None and member.status == MembershipStatus.JOINED:
                return _member_info(member)
            now = self._clock()
            await self._check_joinable(enrollment, challenge, member, now)
            self._check_version(challenge, version)
            cutoff = now - ATTEMPT_WINDOW
            total, per_challenge = await enrollment.failed_counts(user_id, challenge_id, cutoff)
            if total >= MAX_USER_FAILURES or per_challenge >= MAX_CHALLENGE_FAILURES:
                raise EnrollmentError(EnrollmentErrorReason.CODE)
            await enrollment.prune_attempts(cutoff)
            attempt_id = await enrollment.reserve_attempt(user_id, challenge_id, now)
            assert challenge.password_hash is not None
            return AccessTicket(attempt_id, challenge.password_version, challenge.password_hash)

    async def _matches(self, ticket: AccessTicket, code: str) -> bool:
        try:
            return await asyncio.to_thread(self._hasher.verify, ticket.password_hash, code)
        except (InvalidHashError, VerificationError):
            return False

    async def _finish_join(
        self, actor: int, challenge_id: int, ticket: AccessTicket
    ) -> MembershipInfo | EnrollmentError:
        async with self._sessions.begin() as session:
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=True
            )
            challenge = _published(await ChallengesRepository(session).get(challenge_id, lock=True))
            enrollment = EnrollmentRepository(session)
            member = await enrollment.member_for_user(challenge_id, user_id, lock=True)
            if member is not None and member.status == MembershipStatus.JOINED:
                await enrollment.accept_attempt(ticket.id)
                return _member_info(member)
            self._check_version(challenge, ticket.version)
            await enrollment.accept_attempt(ticket.id)
            now = self._clock()
            try:
                await self._check_joinable(enrollment, challenge, member, now)
            except EnrollmentError as error:
                # A valid code does not count as a failure if a seat closed during verification.
                return error
            if member is None:
                member = await enrollment.add_member(challenge_id, user_id, now)
            else:
                member.status = MembershipStatus.JOINED
                member.joined_at = now
                member.ended_at = None
                member.revision += 1
            return _member_info(member)

    async def withdraw(
        self, actor: int, challenge_id: int, membership_id: int, revision: int
    ) -> MembershipInfo:
        async with self._sessions.begin() as session:
            user_id, _ = await self._users.authorize_actor(
                session, actor, Role.PARTICIPANT, lock=True
            )
            challenge = _published(await ChallengesRepository(session).get(challenge_id, lock=True))
            now = self._clock()
            self._check_mutable(challenge, now)
            member = await EnrollmentRepository(session).member_for_user(
                challenge_id, user_id, lock=True
            )
            if member is None or member.id != membership_id:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            return self._end(member, revision, MembershipStatus.WITHDRAWN, now)

    async def roster(
        self, actor: int, challenge_id: int, page: int
    ) -> tuple[ChallengeSummary, list[ParticipantEntry], bool]:
        async with self._managed(actor, challenge_id) as (repository, challenge):
            rows = await repository.roster(
                challenge_id, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
            )
            return (
                ChallengeService.summarize(challenge, self._clock()),
                [_participant(member, user) for member, user in rows[:PAGE_SIZE]],
                len(rows) > PAGE_SIZE,
            )

    async def removal_offer(
        self, actor: int, challenge_id: int, membership_id: int
    ) -> ParticipantEntry:
        async with self._managed(actor, challenge_id) as (repository, challenge):
            self._check_mutable(challenge, self._clock())
            pair = await repository.participant(challenge_id, membership_id)
            if pair is None:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            member, user = pair
            if member.status != MembershipStatus.JOINED:
                raise EnrollmentError(EnrollmentErrorReason.NOT_JOINED)
            return _participant(member, user)

    async def remove(
        self, actor: int, challenge_id: int, membership_id: int, revision: int, reason: str = ""
    ) -> MembershipInfo:
        reason = validate_removal_reason(reason)
        async with self._managed(actor, challenge_id, lock=True) as (repository, challenge):
            now = self._clock()
            self._check_mutable(challenge, now)
            member = await repository.member_by_id(challenge_id, membership_id, lock=True)
            if member is None:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            result = self._end(member, revision, MembershipStatus.REMOVED, now)
            member.removal_reason = reason or None
            return result

    @asynccontextmanager
    async def _managed(
        self, actor: int, challenge_id: int, *, lock: bool = False
    ) -> AsyncIterator[tuple[EnrollmentRepository, Challenge]]:
        async with self._sessions.begin() as session:
            user_id, role = await self._users.authorize_actor(
                session, actor, Role.CHALLENGER, lock=lock
            )
            challenge = _published(await ChallengesRepository(session).get(challenge_id, lock=lock))
            if challenge.owner_id != user_id and role != Role.MANAGER:
                raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
            yield EnrollmentRepository(session), challenge

    @staticmethod
    def _lifecycle(challenge: Challenge, now: datetime) -> Lifecycle:
        return ChallengeService.summarize(challenge, now).lifecycle

    @staticmethod
    def _check_version(challenge: Challenge, version: int | None) -> None:
        if version is not None and challenge.password_version != version:
            raise EnrollmentError(EnrollmentErrorReason.CODE)

    @classmethod
    async def _check_joinable(
        cls,
        enrollment: EnrollmentRepository,
        challenge: Challenge,
        member: Membership | None,
        now: datetime,
    ) -> None:
        if cls._lifecycle(challenge, now) != Lifecycle.REGISTRATION:
            raise EnrollmentError(EnrollmentErrorReason.CLOSED)
        if member is not None and member.status == MembershipStatus.REMOVED:
            raise EnrollmentError(EnrollmentErrorReason.REMOVED)
        assert challenge.capacity is not None
        if await enrollment.joined_count(challenge.id) >= challenge.capacity:
            raise EnrollmentError(EnrollmentErrorReason.FULL)

    @classmethod
    def _check_mutable(cls, challenge: Challenge, now: datetime) -> None:
        if cls._lifecycle(challenge, now) not in (Lifecycle.REGISTRATION, Lifecycle.ACTIVE):
            raise EnrollmentError(EnrollmentErrorReason.READ_ONLY)

    @staticmethod
    def _end(
        member: Membership, revision: int, status: MembershipStatus, now: datetime
    ) -> MembershipInfo:
        if member.revision != revision:
            raise EnrollmentError(EnrollmentErrorReason.STALE)
        if member.status != MembershipStatus.JOINED:
            raise EnrollmentError(EnrollmentErrorReason.NOT_JOINED)
        member.status = status
        member.ended_at = now
        member.revision += 1
        return _member_info(member)


def _published(challenge: Challenge | None) -> Challenge:
    if challenge is None or challenge.status == ChallengeStatus.DRAFT:
        raise EnrollmentError(EnrollmentErrorReason.NOT_FOUND)
    return challenge


def _member_info(member: Membership) -> MembershipInfo:
    return MembershipInfo(
        member.id,
        member.challenge_id,
        member.status,
        member.joined_at,
        member.ended_at,
        member.revision,
    )


def _participant(member: Membership, user: User) -> ParticipantEntry:
    return ParticipantEntry(_member_info(member), user.display_name, user.telegram_id)


def validate_removal_reason(reason: str) -> str:
    reason = reason.strip()
    if len(reason) > 300 or "\x00" in reason:
        raise EnrollmentError(EnrollmentErrorReason.INVALID_REASON)
    return reason
