from datetime import date

from aiogram import Bot, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from challenge_bot.bot import stats_keyboards, stats_texts
from challenge_bot.bot.callbacks import StatsHistory, StatsPanel
from challenge_bot.bot.render import update_panel
from challenge_bot.services.stats import StatsService


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(report, StatsPanel.filter())
    router.callback_query.register(history, StatsHistory.filter())
    return router


async def report(
    callback: CallbackQuery,
    callback_data: StatsPanel,
    bot: Bot,
    state: FSMContext,
    stats: StatsService,
) -> None:
    data = await stats.report(
        callback.from_user.id,
        callback_data.challenge_id,
        callback_data.audience,
        callback_data.scope,
        month=date.fromordinal(callback_data.month) if callback_data.month else None,
        member_id=callback_data.subject or None,
    )
    await state.clear()
    await update_panel(
        callback,
        bot,
        stats_texts.report(data, callback_data.audience),
        stats_keyboards.report(data, callback_data.audience, callback_data.subject),
    )


async def history(
    callback: CallbackQuery,
    callback_data: StatsHistory,
    bot: Bot,
    state: FSMContext,
    stats: StatsService,
) -> None:
    data = await stats.history(
        callback.from_user.id,
        callback_data.key,
        callback_data.activity_id,
        callback_data.audience,
        callback_data.page,
    )
    await state.clear()
    await update_panel(
        callback,
        bot,
        stats_texts.history(data, callback_data.audience),
        stats_keyboards.history(data, callback_data),
    )
