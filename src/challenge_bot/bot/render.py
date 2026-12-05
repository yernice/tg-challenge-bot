from collections.abc import Iterator

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

MAX_TEXT_BYTES = 4096 * 2  # Use UTF-16 code units to size Telegram messages conservatively.


def _panel_parts(
    text: str, keyboard: InlineKeyboardMarkup | None
) -> Iterator[tuple[str, InlineKeyboardMarkup | None]]:
    encoded = text.encode("utf-16-le")
    while len(encoded) > MAX_TEXT_BYTES:
        prefix = encoded[:MAX_TEXT_BYTES].decode("utf-16-le", errors="ignore")
        separator = prefix.rfind("\n\n")
        cut = separator + 2 if separator > 0 else len(prefix)
        yield text[:cut], None
        text = text[cut:]
        encoded = text.encode("utf-16-le")
    yield text, keyboard


async def answer_panel(
    message: Message, text: str, keyboard: InlineKeyboardMarkup | None = None
) -> None:
    for part, markup in _panel_parts(text, keyboard):
        await message.answer(part, reply_markup=markup)


async def update_panel(
    callback: CallbackQuery,
    bot: Bot,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
) -> None:
    await callback.answer()
    parts = _panel_parts(text, keyboard)
    first, markup = next(parts)
    edited = False
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(first, reply_markup=markup)
            edited = True
        except TelegramBadRequest as error:
            detail = error.message.casefold()
            if "message is not modified" in detail:
                edited = True
            elif (
                "message to edit not found" not in detail
                and "message can't be edited" not in detail
            ):
                raise

    if not edited:
        await bot.send_message(callback.from_user.id, first, reply_markup=markup)
    for part, markup in parts:
        await bot.send_message(callback.from_user.id, part, reply_markup=markup)
