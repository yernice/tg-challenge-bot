from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from challenge_bot.bot import challenge_texts, enrollment_texts
from challenge_bot.bot.render import update_panel
from challenge_bot.domain.challenges import (
    ActivityDetails,
    ChallengeDetails,
    ChallengeSummary,
    Frequency,
    Lifecycle,
)
from challenge_bot.domain.memberships import EnrollmentDetails


def challenge_with(activities: tuple[ActivityDetails, ...]) -> ChallengeDetails:
    summary = ChallengeSummary(1, "Training", Lifecycle.DRAFT, None, None, "UTC")
    return ChallengeDetails(summary, None, 10, None, 0, activities)


def test_challenge_details_separate_description_daily_value_and_goal() -> None:
    push_ups = ActivityDetails(
        1, "Push ups", "Keep a steady pace.", "10", Frequency.DAILY, 20, (10,)
    )
    journal = ActivityDetails(2, "Journal", None, "entries", Frequency.WEEKLY, 1, (1,))
    challenge = challenge_with((push_ups, journal))
    expected = (
        "Push ups\n\nKeep a steady pace.\n\n- Daily 10\n- Goal 20\n\n"
        "Journal\n\n- Weekly entries\n- Goal 1"
    )

    assert challenge_texts.details(challenge).endswith(expected)
    assert expected in enrollment_texts.details(EnrollmentDetails(challenge, 0, None))


@pytest.mark.parametrize("description", [None, "", " \n\t "])
def test_activity_without_description_has_one_blank_line(description: str | None) -> None:
    activity = ActivityDetails(1, "Push ups", description, "10", Frequency.DAILY, 20, (10,))

    assert challenge_texts.activity_summary(activity) == "Push ups\n\n- Daily 10\n- Goal 20"


@pytest.mark.asyncio
async def test_long_challenge_keeps_all_descriptions_and_keyboard() -> None:
    activities = tuple(
        ActivityDetails(i, f"Activity {i}", "🏃" * 500, "laps", Frequency.DAILY, 10, (5,))
        for i in range(10)
    )
    text = challenge_texts.details(challenge_with(activities))
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Back", callback_data="back")]]
    )
    callback = AsyncMock(spec=CallbackQuery)
    callback.answer = AsyncMock()
    callback.message = AsyncMock(spec=Message)
    callback.message.edit_text = AsyncMock()
    callback.from_user = User(id=1, is_bot=False, first_name="Participant")
    bot = AsyncMock(spec=Bot)

    await update_panel(callback, bot, text, keyboard)

    callback.answer.assert_awaited_once()
    edited = callback.message.edit_text.await_args
    sent = bot.send_message.await_args_list
    assert sent and edited.kwargs["reply_markup"] is None
    parts = [edited.args[0], *(call.args[1] for call in sent)]
    assert all(0 < len(part.encode("utf-16-le")) <= 8192 for part in parts)
    assert "".join(parts) == text
    assert sent[-1].kwargs["reply_markup"] == keyboard
