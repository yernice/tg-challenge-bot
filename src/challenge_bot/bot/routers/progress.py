from collections.abc import Awaitable
from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from challenge_bot.bot import progress_keyboards as keys
from challenge_bot.bot import progress_texts as strings
from challenge_bot.bot.callbacks import (
    ActivityAction,
    ActivityPanel,
    ProgressAction,
    ProgressPanel,
    QuickProgress,
    UndoProgress,
)
from challenge_bot.bot.render import answer_panel, update_panel
from challenge_bot.bot.states import CustomProgressPrompt, ProgressInput
from challenge_bot.domain.progress import (
    ProgressChange,
    ProgressError,
    ProgressErrorReason,
    parse_amount,
)
from challenge_bot.services.progress import ProgressService

type Panel = tuple[str, InlineKeyboardMarkup]


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(open_panel, ProgressPanel.filter())
    router.callback_query.register(open_activity, ActivityPanel.filter())
    router.callback_query.register(record_preset, QuickProgress.filter())
    router.callback_query.register(undo, UndoProgress.filter())
    router.message.register(custom_amount, ProgressInput.amount, F.text)
    return router


async def dashboard_panel(
    progress: ProgressService, actor: int, challenge_id: int, lead: str = ""
) -> Panel:
    dashboard = await progress.dashboard(actor, challenge_id)
    return strings.dashboard(dashboard, lead), keys.dashboard(dashboard)


async def open_panel(
    callback: CallbackQuery,
    callback_data: ProgressPanel,
    bot: Bot,
    state: FSMContext,
    progress: ProgressService,
) -> None:
    actor, challenge_id = callback.from_user.id, callback_data.challenge_id
    if callback_data.action == ProgressAction.RECENT:
        challenge, entries = await progress.recent(actor, challenge_id)
        panel = strings.recents(challenge, entries), keys.recent(challenge_id, entries)
    else:
        panel = await dashboard_panel(progress, actor, challenge_id)
    await state.clear()
    await update_panel(callback, bot, *panel)


async def open_activity(
    callback: CallbackQuery,
    callback_data: ActivityPanel,
    bot: Bot,
    state: FSMContext,
    progress: ProgressService,
) -> None:
    actor, challenge_id = callback.from_user.id, callback_data.challenge_id

    async def panel() -> Panel:
        view = await progress.activity(
            actor, challenge_id, callback_data.activity_id, date.fromordinal(callback_data.period)
        )
        await state.clear()
        if callback_data.action == ActivityAction.CUSTOM:
            prompt = CustomProgressPrompt(challenge_id, view.activity.id, view.period.start)
            await state.set_state(ProgressInput.amount)
            await state.set_data({"progress_prompt": prompt})
            return f"{strings.activity(view)}\n\n{strings.CUSTOM_PROMPT}", keys.custom(view)
        return strings.activity(view), keys.activity(view)

    await _show_callback(callback, bot, state, progress, challenge_id, panel())


async def record_preset(
    callback: CallbackQuery,
    callback_data: QuickProgress,
    bot: Bot,
    state: FSMContext,
    progress: ProgressService,
) -> None:
    receipt = progress.record(
        callback.from_user.id,
        callback_data.challenge_id,
        callback_data.activity_id,
        callback_data.amount,
        date.fromordinal(callback_data.period),
        f"callback:{callback.id}",
        preset=True,
    )
    await _show_callback(
        callback, bot, state, progress, callback_data.challenge_id, _receipt(state, receipt)
    )


async def custom_amount(message: Message, state: FSMContext, progress: ProgressService) -> None:
    if message.from_user is None or message.text is None:
        return
    prompt = (await state.get_data()).get("progress_prompt")
    if not isinstance(prompt, CustomProgressPrompt):
        await state.clear()
        await message.answer(strings.ERRORS[ProgressErrorReason.INVALID_SOURCE])
        return
    actor = message.from_user.id
    try:
        result = await progress.record(
            actor,
            prompt.challenge_id,
            prompt.activity_id,
            parse_amount(message.text),
            prompt.period_start,
            f"message:{message.chat.id}:{message.message_id}",
        )
    except ProgressError as error:
        if error.reason != ProgressErrorReason.STALE:
            raise
        await state.clear()
        panel = await dashboard_panel(progress, actor, prompt.challenge_id, strings.STALE_SCREEN)
    else:
        await state.clear()
        panel = strings.recorded(result), keys.receipt(result)
    await answer_panel(message, *panel)


async def undo(
    callback: CallbackQuery,
    callback_data: UndoProgress,
    bot: Bot,
    state: FSMContext,
    progress: ProgressService,
) -> None:
    receipt = progress.undo(
        callback.from_user.id, callback_data.challenge_id, callback_data.entry_id
    )
    await _show_callback(
        callback,
        bot,
        state,
        progress,
        callback_data.challenge_id,
        _receipt(state, receipt, undo=True),
    )


async def _receipt(
    state: FSMContext, result: Awaitable[ProgressChange], *, undo: bool = False
) -> Panel:
    change = await result
    await state.clear()
    text = strings.undone(change) if undo else strings.recorded(change)
    return text, keys.receipt(change)


async def _show_callback(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    progress: ProgressService,
    challenge_id: int,
    panel: Awaitable[Panel],
) -> None:
    try:
        rendered = await panel
    except ProgressError as error:
        if error.reason not in (ProgressErrorReason.STALE, ProgressErrorReason.INVALID_PRESET):
            raise
        await state.clear()
        rendered = await dashboard_panel(
            progress, callback.from_user.id, challenge_id, strings.ERRORS[error.reason]
        )
    await update_panel(callback, bot, *rendered)
