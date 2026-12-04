from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from challenge_bot.bot import texts
from challenge_bot.services.users import UserService


def create_router() -> Router:
    router = Router(name=__name__)
    router.message.filter(F.chat.type == ChatType.PRIVATE)

    router.message.register(start, CommandStart())
    router.message.register(help_command, Command("help"))
    router.message.register(cancel, Command("cancel"))
    return router


async def start(message: Message, state: FSMContext, users: UserService) -> None:
    user = message.from_user
    if user is None:
        return

    await state.clear()
    await users.register(
        telegram_id=user.id,
        username=user.username,
        display_name=user.full_name,
    )
    await message.answer(texts.START)


async def help_command(message: Message) -> None:
    await message.answer(texts.HELP)


async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(texts.CANCEL)
