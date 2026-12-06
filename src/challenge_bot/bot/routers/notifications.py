from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from challenge_bot.bot import enrollment_texts, keyboards
from challenge_bot.bot import notification_texts as strings
from challenge_bot.bot.callbacks import (
    EnrollmentAction,
    EnrollmentPanel,
    MenuAction,
    MenuCallback,
    ReminderAction,
    ReminderPanel,
)
from challenge_bot.bot.render import update_panel
from challenge_bot.services.notifications import NotificationService


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(settings, MenuCallback.filter(F.action == MenuAction.SETTINGS))
    router.callback_query.register(reminders, ReminderPanel.filter())
    return router


async def settings(
    callback: CallbackQuery, bot: Bot, state: FSMContext, notifications: NotificationService
) -> None:
    await reminders(callback, ReminderPanel(), bot, state, notifications)


async def reminders(
    callback: CallbackQuery,
    callback_data: ReminderPanel,
    bot: Bot,
    state: FSMContext,
    notifications: NotificationService,
) -> None:
    actor = callback.from_user.id
    challenge_id = callback_data.challenge_id
    action = callback_data.action
    enabled = None if action == ReminderAction.VIEW else action == ReminderAction.ENABLE
    if challenge_id:
        name, muted = await notifications.membership_setting(
            actor, challenge_id, None if enabled is None else not enabled
        )
        text = strings.challenge_settings(name, muted)
        label = strings.UNMUTE_CHALLENGE if muted else strings.MUTE_CHALLENGE
        next_action = ReminderAction.ENABLE if muted else ReminderAction.DISABLE
        back = [
            [
                keyboards.button(
                    enrollment_texts.BACK_TO_DETAILS,
                    EnrollmentPanel(action=EnrollmentAction.DETAILS, challenge_id=challenge_id),
                )
            ]
        ]
    else:
        current = await notifications.global_setting(actor, enabled)
        text = strings.global_settings(current)
        label = strings.REMINDERS_OFF if current else strings.REMINDERS_ON
        next_action = ReminderAction.DISABLE if current else ReminderAction.ENABLE
        back = keyboards.main_menu_link().inline_keyboard
    toggle = keyboards.button(label, ReminderPanel(action=next_action, challenge_id=challenge_id))
    await state.clear()
    await update_panel(callback, bot, text, InlineKeyboardMarkup(inline_keyboard=[[toggle], *back]))
