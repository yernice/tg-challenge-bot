from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from challenge_bot.bot import enrollment_texts, progress_texts, stats_texts, texts
from challenge_bot.bot.callbacks import (
    ActivityAction,
    ActivityPanel,
    EnrollmentAction,
    EnrollmentPanel,
    MembershipPage,
    ProgressAction,
    ProgressPanel,
    QuickProgress,
    StatsPanel,
    UndoProgress,
)
from challenge_bot.bot.challenge_texts import one_line
from challenge_bot.bot.keyboards import button
from challenge_bot.domain.challenges import Frequency
from challenge_bot.domain.memberships import MembershipTab
from challenge_bot.domain.progress import ActivityProgress, Dashboard, ProgressChange, RecentEntry
from challenge_bot.domain.stats import StatsAudience


def dashboard(data: Dashboard) -> InlineKeyboardMarkup:
    challenge_id = data.challenge.id
    rows = [
        [
            button(
                f"{one_line(view.activity.name)[:42]} · {progress_texts.progress_label(view)}",
                _activity(view),
            )
        ]
        for frequency in Frequency
        for view in data.activities
        if view.activity.frequency == frequency
    ]
    rows.extend(
        (
            [
                button(
                    stats_texts.PERSONAL,
                    StatsPanel(challenge_id=challenge_id, audience=StatsAudience.PERSONAL),
                ),
                button(
                    stats_texts.TEAM,
                    StatsPanel(challenge_id=challenge_id, audience=StatsAudience.TEAM),
                ),
            ],
            [
                button(
                    progress_texts.RECENT,
                    ProgressPanel(challenge_id=challenge_id, action=ProgressAction.RECENT),
                )
            ],
            [
                button(
                    progress_texts.DETAILS,
                    EnrollmentPanel(action=EnrollmentAction.DETAILS, challenge_id=challenge_id),
                )
            ],
            [button(enrollment_texts.MY_CHALLENGES, MembershipPage(tab=MembershipTab.ACTIVE))],
        )
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def activity(view: ActivityProgress) -> InlineKeyboardMarkup:
    amounts = view.activity.quick_amounts
    rows = [[_quick(view, amount, f"+{amount}") for amount in amounts]]
    if view.remaining and view.remaining not in amounts:
        rows.append([_quick(view, view.remaining, f"+{view.remaining} remaining")])
    rows.append([button(progress_texts.CUSTOM, _activity(view, ActivityAction.CUSTOM))])
    rows.append([_dashboard(view.challenge_id)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def custom(view: ActivityProgress) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[button(texts.GO_BACK, _activity(view))]])


def receipt(result: ProgressChange) -> InlineKeyboardMarkup:
    view = result.progress
    rows = []
    if result.entry.undone_at is None:
        rows.append(
            [
                button(
                    progress_texts.UNDO,
                    UndoProgress(challenge_id=view.challenge_id, entry_id=result.entry.id),
                )
            ]
        )
    rows.append([button(progress_texts.ADD_MORE, _activity(view)), _dashboard(view.challenge_id)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def recent(challenge_id: int, entries: list[RecentEntry]) -> InlineKeyboardMarkup:
    rows = [
        [
            button(
                f"{progress_texts.UNDO} +{item.entry.amount} · {one_line(item.activity_name)[:34]}",
                UndoProgress(challenge_id=challenge_id, entry_id=item.entry.id),
            )
        ]
        for item in entries
    ]
    rows.append([_dashboard(challenge_id)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _dashboard(challenge_id: int) -> InlineKeyboardButton:
    return button(progress_texts.ACTIVITIES, ProgressPanel(challenge_id=challenge_id))


def _activity(
    view: ActivityProgress, action: ActivityAction = ActivityAction.VIEW
) -> ActivityPanel:
    return ActivityPanel(
        challenge_id=view.challenge_id,
        activity_id=view.activity.id,
        period=view.period.start.toordinal(),
        action=action,
    )


def _quick(view: ActivityProgress, amount: int, label: str) -> InlineKeyboardButton:
    return button(
        label,
        QuickProgress(
            challenge_id=view.challenge_id,
            activity_id=view.activity.id,
            period=view.period.start.toordinal(),
            amount=amount,
        ),
    )
