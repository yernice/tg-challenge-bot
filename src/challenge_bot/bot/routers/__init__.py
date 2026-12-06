import logging

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import ExceptionTypeFilter
from aiogram.types import CallbackQuery, ErrorEvent, Message

from challenge_bot.bot import challenge_texts, enrollment_texts, progress_texts, stats_texts, texts
from challenge_bot.bot.routers import (
    admin,
    challenger,
    common,
    notifications,
    participant,
    progress,
    stats,
)
from challenge_bot.domain.challenges import ChallengeError
from challenge_bot.domain.memberships import EnrollmentError
from challenge_bot.domain.progress import ProgressError
from challenge_bot.domain.stats import StatsError
from challenge_bot.domain.users import UserError

logger = logging.getLogger(__name__)


def create_router() -> Router:
    router = Router(name=__name__)
    private = Router(name="private")
    private.message.filter(F.chat.type == ChatType.PRIVATE)
    private.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    private.include_routers(
        common.create_router(),
        admin.create_router(),
        challenger.create_router(),
        participant.create_router(),
        progress.create_router(),
        stats.create_router(),
        notifications.create_router(),
    )

    fallback = Router(name="callback_fallback")
    fallback.callback_query.register(answer_stale_callback)
    router.include_routers(private, fallback)
    router.errors.register(
        handle_user_error,
        ExceptionTypeFilter(UserError, ChallengeError, EnrollmentError, ProgressError, StatsError),
    )
    router.errors.register(handle_unexpected_error)
    return router


async def answer_stale_callback(callback: CallbackQuery) -> None:
    await callback.answer(texts.STALE_BUTTON)


async def handle_user_error(event: ErrorEvent) -> None:
    error = event.exception
    if isinstance(error, UserError):
        text = texts.ERROR_MESSAGES[error.reason]
    elif isinstance(error, ChallengeError):
        text = challenge_texts.ERRORS[error.reason]
    elif isinstance(error, EnrollmentError):
        text = enrollment_texts.ERRORS[error.reason]
    elif isinstance(error, ProgressError):
        text = progress_texts.ERRORS[error.reason]
    elif isinstance(error, StatsError):
        text = stats_texts.ERRORS[error.reason]
    else:
        raise error
    if event.update.callback_query is not None:
        await event.update.callback_query.answer(text, show_alert=True)
    elif event.update.message is not None:
        await event.update.message.answer(text)


async def handle_unexpected_error(event: ErrorEvent) -> None:
    logger.error("Telegram update failed (%s)", type(event.exception).__name__)
    if isinstance(event.exception, TelegramAPIError):
        return
    try:
        callback = event.update.callback_query
        message = event.update.message
        if (
            callback is not None
            and isinstance(callback.message, Message)
            and callback.message.chat.type == ChatType.PRIVATE
        ):
            await callback.answer(texts.UNEXPECTED_ERROR, show_alert=True)
        elif message is not None and message.chat.type == ChatType.PRIVATE:
            await message.answer(texts.UNEXPECTED_ERROR)
    except TelegramAPIError:
        logger.warning("Could not report an update error to Telegram")
