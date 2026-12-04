from dataclasses import dataclass

from aiogram.fsm.state import State, StatesGroup

from challenge_bot.domain.users import RoleAction


class AdminInput(StatesGroup):
    telegram_id = State()
    confirmation = State()


@dataclass(frozen=True, slots=True)
class PendingRoleChange:
    token: str
    telegram_id: int
    action: RoleAction
