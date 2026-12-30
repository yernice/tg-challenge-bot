from zoneinfo import ZoneInfo

from challenge_bot.bot.challenge_texts import one_line
from challenge_bot.domain.challenges import ChallengeSummary, Frequency
from challenge_bot.domain.progress import (
    ActivityProgress,
    Dashboard,
    ProgressChange,
    ProgressErrorReason,
    RecentEntry,
)

ACTIVITIES = "Activities"
RECENT = "Recent entries"
NO_ENTRIES = "You have no current-period entries to undo."
UNDO = "Undo"
ADD_MORE = "Add more"
CUSTOM = "Custom amount"
CUSTOM_PROMPT = "Send a whole number from 1 to 1,000,000, or use /cancel."
STALE_SCREEN = "This screen is from an earlier period. Here are your current activities."
PRESET_CHANGED = "The remaining amount changed. Choose a new amount."
DETAILS = "Challenge details"

ERRORS = {
    ProgressErrorReason.UNAVAILABLE: "That activity or entry is unavailable.",
    ProgressErrorReason.INACTIVE: "You can log activity only while the challenge is active.",
    ProgressErrorReason.NOT_JOINED: "Only joined participants can log in this challenge.",
    ProgressErrorReason.INVALID_AMOUNT: CUSTOM_PROMPT,
    ProgressErrorReason.STALE: STALE_SCREEN,
    ProgressErrorReason.INVALID_PRESET: PRESET_CHANGED,
    ProgressErrorReason.RATE_LIMITED: "Wait a few seconds before logging another amount.",
    ProgressErrorReason.INVALID_SOURCE: "This submission is unavailable. Open the activity again.",
}


def progress_label(view: ActivityProgress) -> str:
    completed = " ✓" if view.remaining == 0 else ""
    return f"{view.total}/{view.activity.target}{completed}"


def dashboard(data: Dashboard, lead: str = "") -> str:
    blocks = [f"{one_line(data.challenge.name)}\nChallenge progress"]
    if lead:
        blocks.insert(0, lead)
    for frequency in Frequency:
        activities = [
            f"{one_line(view.activity.name)} · {progress_label(view)}"
            for view in data.activities
            if view.activity.frequency == frequency
        ]
        if activities:
            blocks.append("\n".join((frequency.value.title(), *activities)))
    return "\n\n".join(blocks)


def activity(view: ActivityProgress) -> str:
    return (
        f"{one_line(view.activity.name)} · {view.activity.frequency.value.title()}\n"
        f"Challenge progress · {progress_label(view)} · {view.remaining} remaining"
    )


def recorded(result: ProgressChange) -> str:
    if result.changed:
        lead = f"Saved +{result.entry.amount}."
    elif result.entry.undone_at is not None:
        lead = "This entry was already undone."
    else:
        lead = "This entry was already saved."
    return f"{lead}\n\n{activity(result.progress)}"


def undone(result: ProgressChange) -> str:
    lead = f"Undid +{result.entry.amount}." if result.changed else "This entry was already undone."
    return f"{lead}\n\n{activity(result.progress)}"


def recents(challenge: ChallengeSummary, entries: list[RecentEntry]) -> str:
    zone = ZoneInfo(challenge.timezone)
    lines = [f"{RECENT} · {one_line(challenge.name)}"]
    for item in entries:
        local = item.entry.recorded_at.astimezone(zone).strftime("%d %b, %H:%M")
        lines.append(f"{local} · {one_line(item.activity_name)} · +{item.entry.amount}")
    return "\n".join(lines) if entries else f"{lines[0]}\n{NO_ENTRIES}"
