from dataclasses import dataclass
from enum import IntEnum, StrEnum

MAX_TELEGRAM_ID = (1 << 52) - 1


class Role(IntEnum):
    PARTICIPANT = 1
    CHALLENGER = 2
    MANAGER = 3


class RoleAction(StrEnum):
    GRANT = "grant_challenger"
    REVOKE = "revoke_challenger"
    SUSPEND = "suspend_user"
    UNSUSPEND = "unsuspend_user"


@dataclass(frozen=True, slots=True)
class UserProfile:
    telegram_id: int
    username: str | None
    display_name: str
    role: Role
    is_suspended: bool

    @property
    def available_actions(self) -> tuple[RoleAction, ...]:
        if self.role == Role.MANAGER:
            return (RoleAction.UNSUSPEND,) if self.is_suspended else ()
        challenger = RoleAction.GRANT if self.role == Role.PARTICIPANT else RoleAction.REVOKE
        suspension = RoleAction.UNSUSPEND if self.is_suspended else RoleAction.SUSPEND
        return challenger, suspension


class UserErrorReason(StrEnum):
    REGISTRATION_REQUIRED = "registration_required"
    PERMISSION_DENIED = "permission_denied"
    SUSPENDED = "suspended"
    USER_NOT_FOUND = "user_not_found"
    PROTECTED_MANAGER = "protected_manager"
    CHANGE_OUTDATED = "change_outdated"


class UserError(Exception):
    def __init__(self, reason: UserErrorReason) -> None:
        super().__init__(reason)
        self.reason = reason
