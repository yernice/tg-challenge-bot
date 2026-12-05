from datetime import date

import pytest

from challenge_bot.bot.callbacks import ActivityAction, ActivityPanel, QuickProgress
from challenge_bot.domain.progress import ProgressError, ProgressErrorReason, parse_amount


@pytest.mark.parametrize(("raw", "amount"), [("1", 1), (" 00034 ", 34), ("1000000", 1_000_000)])
def test_parse_whole_amount(raw: str, amount: int) -> None:
    assert parse_amount(raw) == amount


@pytest.mark.parametrize("raw", ["", "0", "-1", "+1", "1.5", "1e2", "١", "1000001", "9" * 5000])
def test_invalid_amount(raw: str) -> None:
    with pytest.raises(ProgressError, match=ProgressErrorReason.INVALID_AMOUNT):
        parse_amount(raw)


def test_progress_callbacks_fit_telegram_at_maximum_sizes() -> None:
    ids = {"challenge_id": 2**63 - 1, "activity_id": 2**63 - 1, "period": date.max.toordinal()}
    quick = QuickProgress(**ids, amount=1_000_000)
    custom = ActivityPanel(**ids, action=ActivityAction.CUSTOM)
    for callback in (quick, custom):
        payload = callback.pack()
        assert len(payload.encode("utf-8")) <= 64
        assert type(callback).unpack(payload) == callback
