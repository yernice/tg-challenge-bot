import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from challenge_bot.domain.challenges import ChallengeDetails, ChallengeSummary


class MembershipStatus(StrEnum):
    JOINED = "JOINED"
    WITHDRAWN = "WITHDRAWN"
    REMOVED = "REMOVED"


class MembershipTab(StrEnum):
    UPCOMING = "upcoming"
    ACTIVE = "active"
    COMPLETED = "completed"


class EnrollmentErrorReason(StrEnum):
    NOT_FOUND = "enrollment_not_found"
    CLOSED = "enrollment_closed"
    FULL = "challenge_full"
    CODE = "access_code_rejected"
    REMOVED = "membership_removed"
    NOT_JOINED = "membership_not_joined"
    STALE = "membership_changed"
    READ_ONLY = "membership_read_only"
    INVALID_QUERY = "invalid_search"
    INVALID_REASON = "invalid_removal_reason"


class EnrollmentError(Exception):
    def __init__(self, reason: EnrollmentErrorReason) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class MembershipInfo:
    id: int
    challenge_id: int
    status: MembershipStatus
    joined_at: datetime
    ended_at: datetime | None
    revision: int


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    challenge: ChallengeSummary
    code: str
    capacity: int
    joined_count: int

    @property
    def full(self) -> bool:
        return self.joined_count >= self.capacity


@dataclass(frozen=True, slots=True)
class EnrollmentDetails:
    challenge: ChallengeDetails
    joined_count: int
    membership: MembershipInfo | None

    @property
    def full(self) -> bool:
        assert self.challenge.capacity is not None
        return self.joined_count >= self.challenge.capacity


@dataclass(frozen=True, slots=True)
class ParticipantEntry:
    membership: MembershipInfo
    display_name: str
    telegram_id: int


def invite_code(payload: str | None) -> str | None:
    match = re.fullmatch(r"join_([A-Za-z0-9_-]{1,32})", payload or "")
    return match[1].lower() if match else None
