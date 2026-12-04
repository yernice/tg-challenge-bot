from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message


async def update_panel(
    callback: CallbackQuery,
    bot: Bot,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(text, reply_markup=keyboard)
            return
        except TelegramBadRequest as error:
            detail = error.message.casefold()
            if "message is not modified" in detail:
                return
            if (
                "message to edit not found" not in detail
                and "message can't be edited" not in detail
            ):
                raise

    await bot.send_message(callback.from_user.id, text, reply_markup=keyboard)
