from secrets import token_urlsafe

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from challenge_bot.bot import keyboards, texts
from challenge_bot.bot.callbacks import (
    ConfirmRoleChange,
    FindUser,
    ListUsers,
    PreviewRoleChange,
    ShowUser,
)
from challenge_bot.bot.render import update_panel
from challenge_bot.bot.states import AdminInput, PendingRoleChange
from challenge_bot.domain.users import MAX_TELEGRAM_ID, Role
from challenge_bot.services.users import UserService


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(list_users, ListUsers.filter())
    router.callback_query.register(find_user, FindUser.filter())
    router.callback_query.register(show_user, ShowUser.filter())
    router.callback_query.register(preview_change, PreviewRoleChange.filter())
    router.callback_query.register(confirm_change, ConfirmRoleChange.filter())
    router.message.register(lookup_user, AdminInput.telegram_id, F.text)
    return router


async def list_users(
    callback: CallbackQuery,
    callback_data: ListUsers,
    bot: Bot,
    state: FSMContext,
    users: UserService,
) -> None:
    page = callback_data.page
    profiles, has_next = await users.list_users(callback.from_user.id, page)
    await state.clear()
    await update_panel(
        callback,
        bot,
        texts.user_page(page, bool(profiles)),
        keyboards.user_list(profiles, page, has_next),
    )


async def find_user(
    callback: CallbackQuery, bot: Bot, state: FSMContext, users: UserService
) -> None:
    await users.require_access(callback.from_user.id, Role.MANAGER)
    await state.clear()
    await state.set_state(AdminInput.telegram_id)
    await update_panel(callback, bot, texts.LOOKUP_ID, keyboards.main_menu_link())


async def lookup_user(message: Message, state: FSMContext, users: UserService) -> None:
    if message.from_user is None:
        return
    lookup = (message.text or "").strip()
    numeric = lookup.isascii() and lookup.isdecimal() and len(lookup) <= len(str(MAX_TELEGRAM_ID))
    target_id = int(lookup) if numeric else 0
    if not 0 < target_id <= MAX_TELEGRAM_ID:
        await users.require_access(message.from_user.id, Role.MANAGER)
        await message.answer(texts.INVALID_ID)
        return
    profile = await users.get_managed_user(message.from_user.id, target_id)
    await state.clear()
    await message.answer(texts.user_details(profile), reply_markup=keyboards.user_actions(profile))


async def show_user(
    callback: CallbackQuery,
    callback_data: ShowUser,
    bot: Bot,
    state: FSMContext,
    users: UserService,
) -> None:
    profile = await users.get_managed_user(callback.from_user.id, callback_data.telegram_id)
    await state.clear()
    await update_panel(callback, bot, texts.user_details(profile), keyboards.user_actions(profile))


async def preview_change(
    callback: CallbackQuery,
    callback_data: PreviewRoleChange,
    bot: Bot,
    state: FSMContext,
    users: UserService,
) -> None:
    actor_id = callback.from_user.id
    target = await users.preview_change(actor_id, callback_data.telegram_id, callback_data.action)
    pending = PendingRoleChange(token_urlsafe(12), target.telegram_id, callback_data.action)
    await state.set_state(AdminInput.confirmation)
    await state.set_data({"pending": pending})
    await update_panel(
        callback,
        bot,
        texts.confirm_action(pending.action, target),
        keyboards.role_confirmation(pending.telegram_id, pending.token),
    )


async def confirm_change(
    callback: CallbackQuery,
    callback_data: ConfirmRoleChange,
    bot: Bot,
    state: FSMContext,
    users: UserService,
) -> None:
    pending = (await state.get_data()).get("pending")
    if not isinstance(pending, PendingRoleChange) or pending.token != callback_data.token:
        await callback.answer(texts.EXPIRED_CONFIRMATION, show_alert=True)
        return

    await state.clear()
    target = await users.apply_change(callback.from_user.id, pending.telegram_id, pending.action)
    await update_panel(
        callback,
        bot,
        f"{texts.ACTION_RESULTS[pending.action]}\n\n{texts.user_details(target)}",
        keyboards.user_actions(target),
    )
