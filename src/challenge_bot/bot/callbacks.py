from datetime import date
from enum import StrEnum
from typing import Annotated

from aiogram.filters.callback_data import CallbackData
from pydantic import Field

from challenge_bot.domain.challenges import (
    MAX_AMOUNT,
    ActivityField,
    ChallengeAction,
    ChallengeField,
)
from challenge_bot.domain.memberships import MembershipTab
from challenge_bot.domain.stats import ReportScope, StatsAudience
from challenge_bot.domain.users import MAX_TELEGRAM_ID, Role, RoleAction

type TelegramId = Annotated[int, Field(gt=0, le=MAX_TELEGRAM_ID)]
type RecordId = Annotated[int, Field(gt=0, le=2**63 - 1)]
type OptionalRecordId = Annotated[int, Field(ge=0, le=2**63 - 1)]
type Nonce = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{16}$")]


class MenuAction(StrEnum):
    HOME = "home"
    HELP = "help"
    MY_CHALLENGES = "mine"
    FIND_CHALLENGE = "find"
    SETTINGS = "settings"
    MANAGE_CHALLENGES = "manage"
    CREATE_CHALLENGE = "create"
    ALL_CHALLENGES = "all"


MENU_REQUIREMENTS = {
    MenuAction.MY_CHALLENGES: Role.PARTICIPANT,
    MenuAction.FIND_CHALLENGE: Role.PARTICIPANT,
    MenuAction.SETTINGS: Role.PARTICIPANT,
    MenuAction.MANAGE_CHALLENGES: Role.CHALLENGER,
    MenuAction.CREATE_CHALLENGE: Role.CHALLENGER,
    MenuAction.ALL_CHALLENGES: Role.MANAGER,
}


class MenuCallback(CallbackData, prefix="menu"):
    action: MenuAction


class ReminderAction(StrEnum):
    VIEW = "view"
    ENABLE = "on"
    DISABLE = "off"


class ReminderPanel(CallbackData, prefix="nt"):
    action: ReminderAction = ReminderAction.VIEW
    challenge_id: OptionalRecordId = 0


class ListUsers(CallbackData, prefix="users"):
    page: Annotated[int, Field(ge=0, le=2_147_483_647)]


class FindUser(CallbackData, prefix="user_id"):
    pass


class ShowUser(CallbackData, prefix="user"):
    telegram_id: TelegramId


class PreviewRoleChange(CallbackData, prefix="role"):
    telegram_id: TelegramId
    action: RoleAction


class ConfirmRoleChange(CallbackData, prefix="confirm_role"):
    token: Nonce


CHALLENGE_MENU_ACTIONS = frozenset(
    {MenuAction.CREATE_CHALLENGE, MenuAction.MANAGE_CHALLENGES, MenuAction.ALL_CHALLENGES}
)
ENROLLMENT_MENU_ACTIONS = frozenset({MenuAction.FIND_CHALLENGE, MenuAction.MY_CHALLENGES})


class ChallengeList(CallbackData, prefix="cl"):
    all_owners: bool
    page: Annotated[int, Field(ge=0, le=2_147_483_647)]


class PanelAction(StrEnum):
    VIEW = "view"
    ACTIVITY = "activity"
    ADD_ACTIVITY = "add"
    DATES = "dates"
    SAVE = "save"


class ChallengePanel(CallbackData, prefix="ch"):
    action: PanelAction
    challenge_id: RecordId
    activity_id: OptionalRecordId = 0


class EditChallenge(CallbackData, prefix="ce"):
    challenge_id: RecordId
    field: ChallengeField


class EditActivity(CallbackData, prefix="ae"):
    challenge_id: RecordId
    activity_id: RecordId
    field: ActivityField


class ProposeChallenge(CallbackData, prefix="cp"):
    challenge_id: RecordId
    action: ChallengeAction
    activity_id: OptionalRecordId = 0


class ConfirmChallenge(CallbackData, prefix="cc"):
    token: Nonce


class InputChoice(StrEnum):
    SKIP = "skip"
    DEFAULT = "default"
    DAILY = "daily"
    WEEKLY = "weekly"


class WizardChoice(CallbackData, prefix="wc"):
    token: Nonce
    choice: InputChoice


class EnrollmentAction(StrEnum):
    VIEW = "view"
    DETAILS = "details"
    JOIN = "join"
    WITHDRAW = "leave"


class EnrollmentPanel(CallbackData, prefix="en"):
    action: EnrollmentAction
    challenge_id: RecordId


type PageNumber = Annotated[int, Field(ge=0, le=2_147_483_647)]


class DiscoveryPage(CallbackData, prefix="dp"):
    token: Nonce
    page: PageNumber


class MembershipPage(CallbackData, prefix="mp"):
    tab: MembershipTab
    page: PageNumber = 0


class RosterPage(CallbackData, prefix="rp"):
    challenge_id: RecordId
    page: PageNumber = 0


class ProposeRemoval(CallbackData, prefix="pr"):
    challenge_id: RecordId
    membership_id: RecordId


class EnrollmentDecision(StrEnum):
    PRIVACY = "privacy"
    SKIP_REASON = "skip_reason"
    END = "end"


class EnrollmentChoice(CallbackData, prefix="ec"):
    action: EnrollmentDecision
    token: Nonce


type PeriodOrdinal = Annotated[int, Field(ge=1, le=date.max.toordinal())]


class ProgressAction(StrEnum):
    DASHBOARD = "dashboard"
    RECENT = "recent"


class ProgressPanel(CallbackData, prefix="pp"):
    challenge_id: RecordId
    action: ProgressAction = ProgressAction.DASHBOARD


class ActivityAction(StrEnum):
    VIEW = "view"
    CUSTOM = "custom"


class ActivityPanel(CallbackData, prefix="ap"):
    challenge_id: RecordId
    activity_id: RecordId
    period: PeriodOrdinal
    action: ActivityAction = ActivityAction.VIEW


class QuickProgress(CallbackData, prefix="pq"):
    challenge_id: RecordId
    activity_id: RecordId
    period: PeriodOrdinal
    amount: Annotated[int, Field(ge=1, le=MAX_AMOUNT)]


class UndoProgress(CallbackData, prefix="pu"):
    challenge_id: RecordId
    entry_id: RecordId


class StatsPanel(CallbackData, prefix="sv"):
    challenge_id: RecordId
    audience: StatsAudience
    scope: ReportScope = ReportScope.CURRENT
    subject: OptionalRecordId = 0
    month: Annotated[int, Field(ge=0, le=date.max.toordinal())] = 0


class StatsHistory(CallbackData, prefix="sh"):
    key: RecordId
    activity_id: RecordId
    audience: StatsAudience
    page: PageNumber = 0
