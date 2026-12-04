from enum import StrEnum
from typing import Annotated

from aiogram.filters.callback_data import CallbackData
from pydantic import Field

from challenge_bot.domain.users import MAX_TELEGRAM_ID, Role, RoleAction

type TelegramId = Annotated[int, Field(gt=0, le=MAX_TELEGRAM_ID)]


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
    token: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{16}$")]
