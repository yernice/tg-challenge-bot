from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import ExceptionTypeFilter
from aiogram.types import CallbackQuery, ErrorEvent

from challenge_bot.bot import texts
from challenge_bot.bot.routers import admin, common
from challenge_bot.domain.users import UserError


def create_router() -> Router:
    router = Router(name=__name__)
    private = Router(name="private")
    private.message.filter(F.chat.type == ChatType.PRIVATE)
    private.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    private.include_routers(common.create_router(), admin.create_router())

    fallback = Router(name="callback_fallback")
    fallback.callback_query.register(answer_stale_callback)
    router.include_routers(private, fallback)
    router.errors.register(handle_user_error, ExceptionTypeFilter(UserError))
    return router


async def answer_stale_callback(callback: CallbackQuery) -> None:
    await callback.answer(texts.STALE_BUTTON)


async def handle_user_error(event: ErrorEvent) -> None:
    error = event.exception
    if not isinstance(error, UserError):
        raise error
    text = texts.ERROR_MESSAGES[error.reason]
    if event.update.callback_query is not None:
        await event.update.callback_query.answer(text, show_alert=True)
    elif event.update.message is not None:
        await event.update.message.answer(text)
