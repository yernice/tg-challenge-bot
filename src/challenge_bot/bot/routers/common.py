from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from challenge_bot.bot import enrollment_keyboards, enrollment_texts, keyboards, texts
from challenge_bot.bot.callbacks import (
    CHALLENGE_MENU_ACTIONS,
    ENROLLMENT_MENU_ACTIONS,
    MENU_REQUIREMENTS,
    MenuAction,
    MenuCallback,
)
from challenge_bot.bot.render import answer_panel, update_panel
from challenge_bot.domain.memberships import invite_code
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.users import UserService


def create_router() -> Router:
    router = Router(name=__name__)

    router.message.register(start, CommandStart())
    router.message.register(menu, Command("menu"))
    router.message.register(help_command, Command("help"))
    router.message.register(privacy, Command("privacy"))
    router.message.register(cancel, Command("cancel"))
    router.callback_query.register(
        menu_action,
        MenuCallback.filter(
            ~F.action.in_(CHALLENGE_MENU_ACTIONS | ENROLLMENT_MENU_ACTIONS | {MenuAction.SETTINGS})
        ),
    )
    return router


async def start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    users: UserService,
    memberships: MembershipService,
) -> None:
    user = message.from_user
    if user is None:
        return

    await state.clear()
    profile = await users.register(
        telegram_id=user.id,
        username=user.username,
        display_name=user.full_name,
    )
    code = invite_code(command.args)
    if code is not None and not profile.is_suspended:
        view = await memberships.details(user.id, code=code)
        await answer_panel(
            message, enrollment_texts.details(view), enrollment_keyboards.detail(view)
        )
        return
    await message.answer(
        f"{texts.START}\n\n{texts.menu(profile)}", reply_markup=keyboards.main_menu(profile)
    )


async def menu(message: Message, state: FSMContext, users: UserService) -> None:
    if message.from_user is None:
        return
    profile = await users.get_profile(message.from_user.id)
    await state.clear()
    await message.answer(texts.menu(profile), reply_markup=keyboards.main_menu(profile))


async def help_command(message: Message, privacy_contact: str = "") -> None:
    await message.answer(_with_contact(texts.HELP, privacy_contact))


async def privacy(message: Message, privacy_contact: str = "") -> None:
    text = f"{enrollment_texts.PRIVACY}\n\n{enrollment_texts.REMINDER_POLICY}"
    await message.answer(_with_contact(text, privacy_contact))


def _with_contact(text: str, privacy_contact: str) -> str:
    if not privacy_contact:
        return text
    return f"{text}\n\nFor privacy and deletion requests, contact @{privacy_contact}."


async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(texts.CANCEL)


async def menu_action(
    callback: CallbackQuery,
    callback_data: MenuCallback,
    bot: Bot,
    state: FSMContext,
    users: UserService,
    privacy_contact: str = "",
) -> None:
    await state.clear()
    action = callback_data.action
    if action == MenuAction.HELP:
        text = _with_contact(texts.HELP, privacy_contact)
        await update_panel(callback, bot, text, keyboards.main_menu_link())
    elif action == MenuAction.HOME:
        profile = await users.get_profile(callback.from_user.id)
        await update_panel(callback, bot, texts.menu(profile), keyboards.main_menu(profile))
    else:
        await users.require_access(callback.from_user.id, MENU_REQUIREMENTS[action])
        await callback.answer(texts.UNAVAILABLE)
