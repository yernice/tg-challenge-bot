from challenge_bot.bot import challenge_texts
from challenge_bot.domain.memberships import (
    EnrollmentDetails,
    EnrollmentErrorReason,
    MembershipStatus,
    MembershipTab,
)

FIND = "Find challenge"
SEARCH_PROMPT = "Send part of a challenge name or the public challenge code."
SEARCH_EMPTY = "No upcoming challenges match that search."
MY_CHALLENGES = "My challenges"
ACTIVITY_DASHBOARD = "Activity dashboard"
MY_EMPTY = "You have no challenges in this tab."
PARTICIPANTS = "Participants"
ROSTER_EMPTY = "There are no participants on this page."
NEW_SEARCH = "New search"
JOIN = "Review privacy & join"
ACKNOWLEDGE = "I understand"
CODE_PROMPT = (
    "Send the private access code in this chat. The bot will try to delete your message. "
    "Telegram bot chats are not end-to-end encrypted."
)
STALE = "This prompt expired. Open the challenge again to continue."
FULL = "Full"
JOINED = "You joined the challenge."
WITHDRAW = "Withdraw"
WITHDRAWN = "You withdrew from the challenge."
REMOVE = "Remove participant"
REMOVED = "Participant removed."
REMOVE_REASON = "Send an optional removal reason (up to 300 characters), or tap Skip reason."
SKIP_REASON = "Skip reason"
BACK_TO_DETAILS = "Back to challenge details"
PRIVACY = (
    "Progress is self-reported. The challenge owner and bot managers can see individual progress. "
    "Other participants can see team totals only.\n\n"
    "The bot stores your Telegram ID, profile name and username, membership, and any progress "
    "you submit. Withdrawals and removals keep the membership history. "
    "Contact a bot manager to request deletion.\n\n"
    "Telegram bot chats are not end-to-end encrypted. "
    "Anyone with the private access code can try to join while registration is open."
)
PRIVACY_ACK = "Tap I understand to continue to the access code prompt."
NOTIFICATIONS = "Notifications"
REMINDER_POLICY = (
    "Reminders are on by default. You can turn them off in Settings or mute all notices "
    "for this challenge in its details. Essential cancellation notices still arrive when "
    "global reminders are off, unless you mute the challenge."
)

TAB_LABELS = {
    MembershipTab.UPCOMING: "Upcoming",
    MembershipTab.ACTIVE: "Active",
    MembershipTab.COMPLETED: "Completed",
}
STATUS_LABELS = {
    MembershipStatus.JOINED: "Joined",
    MembershipStatus.WITHDRAWN: "Withdrawn",
    MembershipStatus.REMOVED: "Removed",
}
ERRORS = {
    EnrollmentErrorReason.NOT_FOUND: "That challenge or membership is unavailable.",
    EnrollmentErrorReason.CLOSED: "Registration is closed.",
    EnrollmentErrorReason.FULL: "This challenge is full.",
    EnrollmentErrorReason.CODE: "Could not verify the access code. Check it or try again later.",
    EnrollmentErrorReason.REMOVED: "You were removed and cannot rejoin this challenge.",
    EnrollmentErrorReason.NOT_JOINED: "This membership is no longer joined.",
    EnrollmentErrorReason.STALE: "This membership changed. Open the challenge again.",
    EnrollmentErrorReason.READ_ONLY: "This challenge is read-only.",
    EnrollmentErrorReason.INVALID_QUERY: "Enter 1–80 characters to search for a challenge.",
    EnrollmentErrorReason.INVALID_REASON: REMOVE_REASON,
}


def details(view: EnrollmentDetails, lead: str = "") -> str:
    lines = [challenge_texts.details(view.challenge)]
    lines.append(f"Seats taken {view.joined_count}/{view.challenge.capacity}")
    if view.membership:
        lines.append(f"Your membership · {STATUS_LABELS[view.membership.status]}")
    elif view.full:
        lines.append(FULL)
    if not view.membership or view.membership.status == MembershipStatus.WITHDRAWN:
        lines.extend(("", PRIVACY, REMINDER_POLICY))
    if lead:
        lines.insert(0, f"{lead}\n")
    return "\n".join(lines)


def confirmation(subject: str, *, removal: bool, reason: str = "") -> str:
    if not removal:
        return f"Withdraw from {subject}?"
    return f"Remove {subject}?" + (f"\n\nReason\n{reason}" if reason else "")
