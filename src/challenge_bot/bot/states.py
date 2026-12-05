from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from aiogram.fsm.state import State, StatesGroup

from challenge_bot.domain.challenges import ActivityField, ChallengeAction, ChallengeField
from challenge_bot.domain.users import RoleAction


class AdminInput(StatesGroup):
    telegram_id = State()
    confirmation = State()


@dataclass(frozen=True, slots=True)
class PendingRoleChange:
    token: str
    telegram_id: int
    action: RoleAction


class ChallengeInput(StatesGroup):
    value = State()
    confirm = State()


class WizardFlow(StrEnum):
    CREATE = "create"
    EDIT = "edit"
    EDIT_DATES = "edit_dates"
    ADD_ACTIVITY = "add_activity"
    EDIT_ACTIVITY = "edit_activity"


@dataclass(frozen=True, slots=True)
class DraftPrompt:
    token: str
    flow: WizardFlow
    kind: ChallengeField | ActivityField
    challenge_id: int = 0
    activity_id: int = 0
    activity_fields: dict[ActivityField, str] = field(default_factory=dict)
    new_start_date: str | None = None


@dataclass(frozen=True, slots=True)
class PendingChallengeAction:
    token: str
    challenge_id: int
    revision: int
    action: ChallengeAction
    activity_id: int = 0


class EnrollmentInput(StatesGroup):
    search = State()
    privacy = State()
    access_code = State()
    removal_reason = State()
    confirm_end = State()


@dataclass(frozen=True, slots=True)
class SearchSession:
    token: str
    query: str


@dataclass(frozen=True, slots=True)
class JoinPrompt:
    token: str
    challenge_id: int
    password_version: int


@dataclass(frozen=True, slots=True)
class EndMembership:
    token: str
    challenge_id: int
    membership_id: int
    revision: int
    subject: str
    removal: bool = False
    reason: str = ""


class ProgressInput(StatesGroup):
    amount = State()


@dataclass(frozen=True, slots=True)
class CustomProgressPrompt:
    challenge_id: int
    activity_id: int
    period_start: date
