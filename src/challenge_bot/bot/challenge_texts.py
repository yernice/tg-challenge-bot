from challenge_bot.domain.challenges import (
    ActivityDetails,
    ActivityField,
    ChallengeAction,
    ChallengeDetails,
    ChallengeErrorReason,
    ChallengeField,
    Lifecycle,
    Publication,
)

OWN_CHALLENGES = "Manage challenges"
ALL_CHALLENGES = "All challenges"
EMPTY_LIST = "There are no challenges on this page."
EDIT_DATES = "Edit dates"
ADD_ACTIVITY = "Add activity"
SAVE_DRAFT = "Save draft"
DRAFT_SAVED = "Draft saved. Resume it from Manage challenges."
DRAFT_DELETED = "Draft deleted."
CHALLENGE_CANCELLED = "Challenge cancelled."
ACTIVITY_REMOVED = "Activity removed."
PUBLISH = "Preview & publish"
DELETE_DRAFT = "Delete draft"
BACK_TO_CHALLENGE = "Back to challenge"
BACK_TO_ACTIVITY = "Back to activity"
CHOOSE_INPUT = "Choose an option or send a value."
SKIP = "Skip"
USE_DEFAULT = "Use {timezone}"
UNSET = "Not set"
NO_ACTIVITIES = "Add at least one activity before publishing."
STALE_INPUT = "This prompt expired. Use Manage challenges to open the saved draft."
CAPACITY_INCREASE = "Increase capacity"
INCREASE_PROMPT = "Send a new capacity greater than {capacity}, up to 500."

LIFECYCLE_LABELS = {
    Lifecycle.DRAFT: "Draft",
    Lifecycle.REGISTRATION: "Registration",
    Lifecycle.ACTIVE: "Active",
    Lifecycle.COMPLETED: "Completed",
    Lifecycle.CANCELLED: "Cancelled",
}

CHALLENGE_PROMPTS = {
    ChallengeField.NAME: "Send a challenge name (1–80 characters).",
    ChallengeField.DESCRIPTION: "Send a description (up to 1,000 characters), or tap Skip.",
    ChallengeField.START_DATE: "Send the start date as YYYY-MM-DD.",
    ChallengeField.END_DATE: "Send the inclusive end date as YYYY-MM-DD.",
    ChallengeField.TIMEZONE: "Send an IANA timezone, such as Asia/Almaty, or choose the default.",
    ChallengeField.CAPACITY: "Send the maximum number of participants (1–500).",
}

ACTIVITY_PROMPTS = {
    ActivityField.NAME: "Send an activity name (1–60 characters).",
    ActivityField.DESCRIPTION: "Send an activity description (up to 500 characters), or tap Skip.",
    ActivityField.UNIT: (
        "Send a unit or minimum label (1–30 characters), such as pages or 10 repetitions."
    ),
    ActivityField.FREQUENCY: "Choose Daily or Weekly.",
    ActivityField.TARGET: (
        "Send the total goal for the whole challenge, from 1 to 1,000,000. "
        "For example, 10 push ups each day for 7 days is a goal of 70."
    ),
    ActivityField.QUICK_AMOUNTS: "Send 1–4 distinct quick amounts, e.g. 25, 50, 100.",
}

CHALLENGE_FIELDS = {
    ChallengeField.NAME: "Name",
    ChallengeField.DESCRIPTION: "Description",
    ChallengeField.TIMEZONE: "Timezone",
    ChallengeField.CAPACITY: "Capacity",
}

ACTIVITY_FIELDS = {
    ActivityField.NAME: "Name",
    ActivityField.DESCRIPTION: "Description",
    ActivityField.UNIT: "Unit",
    ActivityField.FREQUENCY: "Frequency",
    ActivityField.TARGET: "Challenge goal",
    ActivityField.QUICK_AMOUNTS: "Quick amounts",
}

ACTION_LABELS = {
    ChallengeAction.PUBLISH: "Publish challenge",
    ChallengeAction.CANCEL: "Cancel challenge",
    ChallengeAction.DELETE: DELETE_DRAFT,
    ChallengeAction.ROTATE: "Rotate access code",
    ChallengeAction.REMOVE_ACTIVITY: "Remove activity",
}

ERRORS = {
    ChallengeErrorReason.NOT_FOUND: "That challenge is unavailable.",
    ChallengeErrorReason.ACTIVITY_NOT_FOUND: "That activity is unavailable.",
    ChallengeErrorReason.DRAFT_ONLY: "This action is available for drafts only.",
    ChallengeErrorReason.INVALID_NAME: CHALLENGE_PROMPTS[ChallengeField.NAME],
    ChallengeErrorReason.INVALID_DESCRIPTION: CHALLENGE_PROMPTS[ChallengeField.DESCRIPTION],
    ChallengeErrorReason.INVALID_DATE: "Enter a valid date in YYYY-MM-DD format.",
    ChallengeErrorReason.INVALID_RANGE: "Use an inclusive date range of 1–366 days.",
    ChallengeErrorReason.INVALID_TIMEZONE: CHALLENGE_PROMPTS[ChallengeField.TIMEZONE],
    ChallengeErrorReason.INVALID_CAPACITY: CHALLENGE_PROMPTS[ChallengeField.CAPACITY],
    ChallengeErrorReason.INVALID_ACTIVITY_NAME: ACTIVITY_PROMPTS[ActivityField.NAME],
    ChallengeErrorReason.INVALID_ACTIVITY_DESCRIPTION: ACTIVITY_PROMPTS[ActivityField.DESCRIPTION],
    ChallengeErrorReason.INVALID_UNIT: ACTIVITY_PROMPTS[ActivityField.UNIT],
    ChallengeErrorReason.INVALID_FREQUENCY: ACTIVITY_PROMPTS[ActivityField.FREQUENCY],
    ChallengeErrorReason.INVALID_TARGET: ACTIVITY_PROMPTS[ActivityField.TARGET],
    ChallengeErrorReason.INVALID_PRESETS: ACTIVITY_PROMPTS[ActivityField.QUICK_AMOUNTS],
    ChallengeErrorReason.DUPLICATE_ACTIVITY: "An activity with that name already exists.",
    ChallengeErrorReason.MAX_ACTIVITIES: "A challenge can have at most 10 activities.",
    ChallengeErrorReason.INCOMPLETE: "Set the dates and capacity and add at least one activity.",
    ChallengeErrorReason.FUTURE_START: "Choose a future start date in the challenge timezone.",
    ChallengeErrorReason.CANNOT_CANCEL: "You can cancel a published challenge before it ends.",
    ChallengeErrorReason.REGISTRATION_ONLY: "This action is available before the challenge starts.",
    ChallengeErrorReason.CAPACITY_INCREASE_ONLY: "Enter a capacity greater than the current one.",
    ChallengeErrorReason.STALE: "This challenge changed. Open it again to see the latest details.",
}


def one_line(text: str) -> str:
    return " ".join(text.split())


def activity_summary(activity: ActivityDetails) -> str:
    blocks = [one_line(activity.name)]
    if activity.description and activity.description.strip():
        blocks.append(activity.description)
    frequency = activity.frequency.value.title()
    blocks.append(f"- {frequency} {one_line(activity.unit)}\n- Goal {activity.target}")
    return "\n\n".join(blocks)


def activity_details(activity: ActivityDetails) -> str:
    quick_amounts = ", ".join(map(str, activity.quick_amounts))
    return f"{activity_summary(activity)}\n- Quick amounts {quick_amounts}"


def invite_link(code: str, bot_username: str) -> str:
    return f"https://t.me/{bot_username}?start=join_{code}"


def details(challenge: ChallengeDetails, username: str | None = None) -> str:
    summary = challenge.summary
    lines = [
        one_line(summary.name),
        LIFECYCLE_LABELS[summary.lifecycle],
        f"Dates: {summary.start_date or UNSET} through {summary.end_date or UNSET}",
        f"Timezone: {summary.timezone}",
        f"Capacity: {challenge.capacity or UNSET}",
    ]
    if challenge.description:
        lines.extend(("", challenge.description))
    if challenge.code:
        lines.append(f"Challenge code: {challenge.code}")
        if username and summary.lifecycle == Lifecycle.REGISTRATION:
            lines.append(invite_link(challenge.code, username))
    lines.append("")
    activities = "\n\n".join(activity_summary(activity) for activity in challenge.activities)
    lines.append(activities or NO_ACTIVITIES)
    return "\n".join(lines)


def confirmation(
    action: ChallengeAction, challenge: ChallengeDetails, activity: ActivityDetails | None = None
) -> str:
    if activity:
        description = activity_details(activity)
    else:
        description = details(challenge)
    return f"{ACTION_LABELS[action]}?\n\n{description}"


def publication(result: Publication, username: str, *, rotated: bool) -> str:
    code = result.challenge.code
    assert code is not None
    header = "Access code rotated." if rotated else "Challenge published."
    return (
        f"{header}\nChallenge code: {code}\n"
        f"Invite link: {invite_link(code, username)}\n"
        f"Access code: {result.access_code}\n\n"
        "Save the access code now. It is shown once. "
        "Telegram bot chats are not end-to-end encrypted."
    )
