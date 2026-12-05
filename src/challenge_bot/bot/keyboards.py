from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from challenge_bot.bot import texts
from challenge_bot.bot.callbacks import (
    ConfirmRoleChange,
    FindUser,
    ListUsers,
    MenuAction,
    MenuCallback,
    PreviewRoleChange,
    ShowUser,
)
from challenge_bot.domain.users import Role, UserProfile


def button(label: str, callback: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label, callback_data=callback.pack())


def main_menu(profile: UserProfile) -> InlineKeyboardMarkup:
    help_button = menu_button(MenuAction.HELP)
    if profile.is_suspended:
        return InlineKeyboardMarkup(inline_keyboard=[[help_button]])

    rows = [
        [menu_button(MenuAction.MY_CHALLENGES), menu_button(MenuAction.FIND_CHALLENGE)],
        [menu_button(MenuAction.SETTINGS), help_button],
    ]
    if profile.role >= Role.CHALLENGER:
        rows.append(
            [menu_button(MenuAction.MANAGE_CHALLENGES), menu_button(MenuAction.CREATE_CHALLENGE)]
        )
    if profile.role == Role.MANAGER:
        rows.append(
            [button(texts.USERS, ListUsers(page=0)), menu_button(MenuAction.ALL_CHALLENGES)]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_button(action: MenuAction, *, label: str | None = None) -> InlineKeyboardButton:
    return button(label or texts.MENU_LABELS[action], MenuCallback(action=action))


def main_menu_link() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[button(texts.BACK_TO_MENU, MenuCallback(action=MenuAction.HOME))]]
    )


def user_list(profiles: list[UserProfile], page: int, has_next: bool) -> InlineKeyboardMarkup:
    rows = [
        [
            button(
                f"{texts.display_name(profile)[:32]} · {profile.telegram_id}",
                ShowUser(telegram_id=profile.telegram_id),
            )
        ]
        for profile in profiles
    ]
    navigation = []
    if page > 0:
        navigation.append(button(texts.PREVIOUS_PAGE, ListUsers(page=page - 1)))
    if has_next:
        navigation.append(button(texts.NEXT_PAGE, ListUsers(page=page + 1)))
    if navigation:
        rows.append(navigation)
    rows.append([button(texts.FIND_USER, FindUser())])
    rows.extend(main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_actions(profile: UserProfile) -> InlineKeyboardMarkup:
    rows = [
        [
            button(
                texts.ACTION_LABELS[action],
                PreviewRoleChange(telegram_id=profile.telegram_id, action=action),
            )
        ]
        for action in profile.available_actions
    ]
    rows.append([button(texts.USERS, ListUsers(page=0))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def role_confirmation(telegram_id: int, token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [button(texts.CONFIRM, ConfirmRoleChange(token=token))],
            [button(texts.GO_BACK, ShowUser(telegram_id=telegram_id))],
        ]
    )
