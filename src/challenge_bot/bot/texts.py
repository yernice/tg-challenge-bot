from challenge_bot.bot.callbacks import MenuAction
from challenge_bot.domain.users import Role, RoleAction, UserErrorReason, UserProfile

START = "Welcome to the Challenge Bot. You're registered. Use /help to see available commands."

HELP = (
    "Available commands\n"
    "/start — Register or refresh your Telegram details.\n"
    "/menu — Open your menu and see your Telegram ID.\n"
    "/help — Show this message.\n"
    "/privacy — See what the bot stores and who can view it.\n"
    "/cancel — Clear any current input.\n\n"
    "Monthly reports use calendar months. A weekly period counts in the month when its "
    "last challenge day falls.\n\n"
    "Use Settings to turn reminders on or off. Open Notifications in Challenge details "
    "to mute all notices for that challenge."
)

CANCEL = "Current input cleared. Use /help to see available commands."
UNAVAILABLE = "This feature will be available in a later increment."
UNEXPECTED_ERROR = (
    "Something went wrong. Use /menu to refresh and check the result before retrying."
)
STALE_BUTTON = "This button is unavailable. Use /menu to refresh."
EXPIRED_CONFIRMATION = "This confirmation expired. Open Users & roles to start again."
LOOKUP_ID = "Send the registered user's numeric Telegram ID, or use /cancel."
INVALID_ID = "Enter a valid positive Telegram ID. The user can find it with /menu."
USERS = "Users & roles"
FIND_USER = "Find by Telegram ID"
BACK_TO_MENU = "Main menu"
PREVIOUS_PAGE = "Previous"
NEXT_PAGE = "Next"
CONFIRM = "Confirm"
GO_BACK = "Go back"
ACTIVE = "Active"
SUSPENDED = "Suspended"

MENU_LABELS = {
    MenuAction.MY_CHALLENGES: "My challenges",
    MenuAction.FIND_CHALLENGE: "Find challenge",
    MenuAction.SETTINGS: "Settings",
    MenuAction.HELP: "Help",
    MenuAction.MANAGE_CHALLENGES: "Manage challenges",
    MenuAction.CREATE_CHALLENGE: "Create challenge",
    MenuAction.ALL_CHALLENGES: "All challenges",
}

ROLE_LABELS = {
    Role.PARTICIPANT: "Participant",
    Role.CHALLENGER: "Challenger",
    Role.MANAGER: "Manager",
}

ACTION_LABELS = {
    RoleAction.GRANT: "Grant challenger",
    RoleAction.REVOKE: "Revoke challenger",
    RoleAction.SUSPEND: "Suspend user",
    RoleAction.UNSUSPEND: "Unsuspend user",
}

ACTION_RESULTS = {
    RoleAction.GRANT: "Challenger access granted.",
    RoleAction.REVOKE: "Challenger access revoked.",
    RoleAction.SUSPEND: "User suspended.",
    RoleAction.UNSUSPEND: "User restored.",
}

ERROR_MESSAGES = {
    UserErrorReason.REGISTRATION_REQUIRED: "Send /start to register first.",
    UserErrorReason.PERMISSION_DENIED: "You don't have permission to do that.",
    UserErrorReason.SUSPENDED: "Your account is suspended. Contact a manager to restore access.",
    UserErrorReason.USER_NOT_FOUND: "No registered user has that Telegram ID.",
    UserErrorReason.PROTECTED_MANAGER: "This action is unavailable for environment managers.",
    UserErrorReason.CHANGE_OUTDATED: "The user's access has changed. Open their profile again.",
}


def menu(profile: UserProfile) -> str:
    lines = [f"Role: {ROLE_LABELS[profile.role]}", f"Your Telegram ID: {profile.telegram_id}"]
    if profile.is_suspended:
        lines.append(ERROR_MESSAGES[UserErrorReason.SUSPENDED])
    return "\n".join(lines)


def display_name(profile: UserProfile) -> str:
    return " ".join(profile.display_name.split())


def user_details(profile: UserProfile) -> str:
    name = display_name(profile)
    if profile.username:
        name = f"{name} (@{profile.username})"
    status = SUSPENDED if profile.is_suspended else ACTIVE
    return (
        f"{name}\nTelegram ID: {profile.telegram_id}\n"
        f"Role: {ROLE_LABELS[profile.role]}\nStatus: {status}"
    )


def user_page(page: int, has_users: bool) -> str:
    if not has_users:
        return f"{USERS}\nNo users on this page."
    return f"{USERS}\nPage {page + 1}"


def confirm_action(action: RoleAction, profile: UserProfile) -> str:
    return f"{ACTION_LABELS[action]}?\n\n{user_details(profile)}"
