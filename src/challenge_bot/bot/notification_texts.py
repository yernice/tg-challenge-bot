from challenge_bot.bot.challenge_texts import one_line
from challenge_bot.domain.notifications import Notice, NoticeKind

TITLES = {
    NoticeKind.NOON: "Noon progress reminder",
    NoticeKind.DAILY: "Daily progress reminder",
    NoticeKind.WEEKLY: "Weekly progress reminder",
    NoticeKind.MONTHLY: "Monthly summary",
    NoticeKind.START: "Challenge started",
    NoticeKind.FINAL: "Challenge completed",
    NoticeKind.CANCEL: "Challenge cancelled",
}

OPEN_DASHBOARD = "Open activity dashboard"
OPEN_DETAILS = "Challenge details"
PERSONAL_STATS = "Personal stats"
MUTE_CHALLENGE = "Mute challenge"
UNMUTE_CHALLENGE = "Unmute challenge"
REMINDERS_ON = "Turn reminders on"
REMINDERS_OFF = "Turn reminders off"


def global_settings(enabled: bool) -> str:
    status = "on" if enabled else "off"
    return (
        f"Settings\n\nReminders are {status}. Daily reminders are due at 12:00 and 20:00 "
        "in each challenge's timezone. This setting also covers weekly reminders, start notices, "
        "and monthly and final summaries. Essential cancellation notices can still arrive. "
        "To stop all notices for one challenge, mute it in Challenge details."
    )


def challenge_settings(name: str, muted: bool) -> str:
    status = "muted" if muted else "unmuted"
    return (
        f"{one_line(name)}\n\nChallenge notifications are {status}. "
        "Muting this challenge stops all its notices, including cancellation. "
        "When unmuted, reminders follow your global Settings."
    )


def message(notice: Notice) -> str:
    lines = [f"{TITLES[notice.kind]} · {one_line(notice.challenge_name)}"]
    if notice.kind == NoticeKind.MONTHLY:
        lines.append(notice.period_key.strftime("%B %Y"))
    if notice.activity_rows:
        lines.append("")
    for row in notice.activity_rows:
        goal = row.goal
        name, unit = one_line(goal.name), one_line(goal.unit)
        first, _, label = unit.partition(" ")
        if first.isascii() and first.isdecimal():
            unit = label
        if row.personal is not None:
            personal = row.personal
            line = (
                f"{name} — {personal.amount}/{personal.target}"
                f"{' ' + unit if unit else ''}, {personal.remaining} remaining"
            )
            if row.team is not None:
                line += f" · Team {row.team.credited}/{row.team.goal} credited"
        else:
            line = f"{name} — Challenge goal {goal.target}{' ' + unit if unit else ''}"
        lines.append(line)
        if row.completion is not None:
            completion = row.completion
            ratio = f"{completion.completed}/{completion.eligible}" if completion.eligible else "—"
            lines.append(f"Period minimums met · {ratio}")
    return "\n".join(lines)
