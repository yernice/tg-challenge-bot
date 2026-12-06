from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from challenge_bot.bot import keyboards
from challenge_bot.bot import notification_texts as strings
from challenge_bot.bot.callbacks import EnrollmentAction, EnrollmentPanel, ProgressPanel, StatsPanel
from challenge_bot.domain.notifications import DeliveryError, DeliveryIssue, Notice, NoticeKind
from challenge_bot.domain.stats import ReportScope, StatsAudience


class TelegramNotificationTransport:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send(self, notice: Notice) -> None:
        label, callback = _destination(notice)
        markup = InlineKeyboardMarkup(inline_keyboard=[[keyboards.button(label, callback)]])
        try:
            await self._bot.send_message(
                notice.telegram_id, strings.message(notice), reply_markup=markup
            )
        except TelegramRetryAfter as error:
            raise DeliveryError(DeliveryIssue.RATE_LIMITED, error.retry_after) from None
        except TelegramForbiddenError:
            raise DeliveryError(DeliveryIssue.BLOCKED) from None
        except (TelegramNetworkError, TelegramServerError):
            raise DeliveryError(DeliveryIssue.TEMPORARY) from None
        except TelegramAPIError:
            raise DeliveryError(DeliveryIssue.PERMANENT) from None


def _destination(notice: Notice) -> tuple[str, CallbackData]:
    challenge_id = notice.challenge_id
    if notice.kind == NoticeKind.CANCEL:
        return strings.OPEN_DETAILS, EnrollmentPanel(
            challenge_id=challenge_id, action=EnrollmentAction.DETAILS
        )
    if notice.kind in (NoticeKind.MONTHLY, NoticeKind.FINAL):
        monthly = notice.kind == NoticeKind.MONTHLY
        return strings.PERSONAL_STATS, StatsPanel(
            challenge_id=challenge_id,
            audience=StatsAudience.PERSONAL,
            scope=ReportScope.MONTH if monthly else ReportScope.CHALLENGE,
            month=notice.period_key.toordinal() if monthly else 0,
        )
    return strings.OPEN_DASHBOARD, ProgressPanel(challenge_id=challenge_id)
