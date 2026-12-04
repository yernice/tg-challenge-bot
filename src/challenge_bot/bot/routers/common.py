from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from challenge_bot.bot import keyboards, texts
from challenge_bot.bot.callbacks import (
    CHALLENGE_MENU_ACTIONS,
    MENU_REQUIREMENTS,
    MenuAction,
    MenuCallback,
)
from challenge_bot.bot.render import update_panel
from challenge_bot.services.users import UserService


def create_router() -> Router:
    router = Router(name=__name__)

    router.message.register(start, CommandStart())
    router.message.register(menu, Command("menu"))
    router.message.register(help_command, Command("help"))
    router.message.register(cancel, Command("cancel"))
    router.callback_query.register(
        menu_action, MenuCallback.filter(~F.action.in_(CHALLENGE_MENU_ACTIONS))
    )
    return router


async def start(message: Message, state: FSMContext, users: UserService) -> None:
    user = message.from_user
    if user is None:
        return

    await state.clear()
    profile = await users.register(
        telegram_id=user.id,
        username=user.username,
        display_name=user.full_name,
    )
    await message.answer(
        f"{texts.START}\n\n{texts.menu(profile)}", reply_markup=keyboards.main_menu(profile)
    )


async def menu(message: Message, state: FSMContext, users: UserService) -> None:
    if message.from_user is None:
        return
    profile = await users.get_profile(message.from_user.id)
    await state.clear()
    await message.answer(texts.menu(profile), reply_markup=keyboards.main_menu(profile))


async def help_command(message: Message) -> None:
    await message.answer(texts.HELP)


async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(texts.CANCEL)


async def menu_action(
    callback: CallbackQuery,
    callback_data: MenuCallback,
    bot: Bot,
    state: FSMContext,
    users: UserService,
) -> None:
    await state.clear()
    action = callback_data.action
    if action == MenuAction.HELP:
        await update_panel(callback, bot, texts.HELP, keyboards.main_menu_link())
    elif action == MenuAction.HOME:
        profile = await users.get_profile(callback.from_user.id)
        await update_panel(callback, bot, texts.menu(profile), keyboards.main_menu(profile))
    else:
        await users.require_access(callback.from_user.id, MENU_REQUIREMENTS[action])
        await callback.answer(texts.UNAVAILABLE)
