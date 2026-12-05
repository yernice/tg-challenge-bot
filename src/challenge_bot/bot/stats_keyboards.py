from aiogram.types import InlineKeyboardMarkup

from challenge_bot.bot import enrollment_texts, stats_texts, texts
from challenge_bot.bot.callbacks import (
    ChallengePanel,
    EnrollmentAction,
    EnrollmentPanel,
    PanelAction,
    ProgressPanel,
    RosterPage,
    StatsHistory,
    StatsPanel,
)
from challenge_bot.bot.challenge_texts import one_line
from challenge_bot.bot.keyboards import button
from challenge_bot.domain.challenges import Lifecycle
from challenge_bot.domain.memberships import MembershipStatus
from challenge_bot.domain.stats import History, Report, ReportScope, StatsAudience


def report(data: Report, audience: StatsAudience, subject: int = 0) -> InlineKeyboardMarkup:
    challenge = data.challenge
    scopes = (
        (ReportScope.MONTH, ReportScope.CHALLENGE)
        if challenge.lifecycle in (Lifecycle.CANCELLED, Lifecycle.COMPLETED)
        else tuple(ReportScope)
    )
    rows = [
        [
            button(
                stats_texts.SCOPE_LABELS[scope],
                StatsPanel(
                    challenge_id=challenge.id, audience=audience, scope=scope, subject=subject
                ),
            )
            for scope in scopes
        ]
    ]
    if data.month:
        navigation = [
            button(
                f"{month:%b %Y}",
                StatsPanel(
                    challenge_id=challenge.id,
                    audience=audience,
                    scope=ReportScope.MONTH,
                    subject=subject,
                    month=month.toordinal(),
                ),
            )
            for month in (data.month.previous, data.month.following)
            if month is not None
        ]
        if navigation:
            rows.append(navigation)
    rows.extend(
        [
            button(
                f"{stats_texts.HISTORY} · {one_line(line.goal.name)[:38]}",
                StatsHistory(
                    key=subject if audience == StatsAudience.MEMBER else challenge.id,
                    activity_id=line.goal.id,
                    audience=audience,
                ),
            )
        ]
        for line in data.activities
    )
    if audience == StatsAudience.MEMBER:
        rows.append([button(enrollment_texts.PARTICIPANTS, RosterPage(challenge_id=challenge.id))])
    elif audience == StatsAudience.OWNER:
        rows.append(
            [
                button(enrollment_texts.PARTICIPANTS, RosterPage(challenge_id=challenge.id)),
                button(
                    texts.GO_BACK,
                    ChallengePanel(action=PanelAction.VIEW, challenge_id=challenge.id),
                ),
            ]
        )
    elif challenge.lifecycle == Lifecycle.ACTIVE and (
        audience == StatsAudience.TEAM or data.member_status == MembershipStatus.JOINED
    ):
        rows.append(
            [button(enrollment_texts.ACTIVITY_DASHBOARD, ProgressPanel(challenge_id=challenge.id))]
        )
    else:
        rows.append(
            [
                button(
                    texts.GO_BACK,
                    EnrollmentPanel(action=EnrollmentAction.DETAILS, challenge_id=challenge.id),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def history(data: History, payload: StatsHistory) -> InlineKeyboardMarkup:
    nav = []
    if payload.page > 0:
        nav.append(
            button(texts.PREVIOUS_PAGE, payload.model_copy(update={"page": payload.page - 1}))
        )
    if data.has_next:
        nav.append(button(texts.NEXT_PAGE, payload.model_copy(update={"page": payload.page + 1})))
    back = button(
        stats_texts.BACK_TO_REPORT,
        StatsPanel(
            challenge_id=data.challenge.id,
            audience=payload.audience,
            scope=ReportScope.CHALLENGE,
            subject=payload.key if payload.audience == StatsAudience.MEMBER else 0,
        ),
    )
    return InlineKeyboardMarkup(inline_keyboard=[nav, [back]] if nav else [[back]])
