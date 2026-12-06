from datetime import date

import pytest
from aiogram.filters.callback_data import CallbackData

from challenge_bot.bot.callbacks import (
    ActivityAction,
    ActivityPanel,
    EditActivity,
    ProposeChallenge,
    QuickProgress,
    StatsHistory,
    StatsPanel,
)
from challenge_bot.domain.challenges import MAX_AMOUNT, ActivityField, ChallengeAction
from challenge_bot.domain.stats import ReportScope, StatsAudience

MAX_ID = 2**63 - 1
MAX_ORDINAL = date.max.toordinal()


@pytest.mark.parametrize(
    "callback",
    [
        ActivityPanel(
            challenge_id=MAX_ID,
            activity_id=MAX_ID,
            period=MAX_ORDINAL,
            action=ActivityAction.CUSTOM,
        ),
        EditActivity(challenge_id=MAX_ID, activity_id=MAX_ID, field=ActivityField.QUICK_AMOUNTS),
        ProposeChallenge(
            challenge_id=MAX_ID, activity_id=MAX_ID, action=ChallengeAction.REMOVE_ACTIVITY
        ),
        QuickProgress(
            challenge_id=MAX_ID, activity_id=MAX_ID, period=MAX_ORDINAL, amount=MAX_AMOUNT
        ),
        StatsHistory(key=MAX_ID, activity_id=MAX_ID, audience=StatsAudience.MEMBER, page=2**31 - 1),
        StatsPanel(
            challenge_id=MAX_ID,
            audience=StatsAudience.MEMBER,
            scope=ReportScope.MONTH,
            subject=MAX_ID,
            month=MAX_ORDINAL,
        ),
    ],
)
def test_largest_callbacks_fit_telegram_and_round_trip(callback: CallbackData) -> None:
    packed = callback.pack()
    assert len(packed.encode("utf-8")) <= 64
    assert type(callback).unpack(packed) == callback
