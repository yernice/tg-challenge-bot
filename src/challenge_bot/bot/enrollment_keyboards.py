from collections.abc import Callable

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from challenge_bot.bot import challenge_texts, keyboards, stats_texts, texts
from challenge_bot.bot import enrollment_texts as strings
from challenge_bot.bot.callbacks import (
    ChallengePanel,
    DiscoveryPage,
    EnrollmentAction,
    EnrollmentChoice,
    EnrollmentDecision,
    EnrollmentPanel,
    MembershipPage,
    MenuAction,
    PanelAction,
    ProgressPanel,
    ProposeRemoval,
    ReminderPanel,
    RosterPage,
    StatsPanel,
)
from challenge_bot.bot.states import EndMembership
from challenge_bot.domain.challenges import ChallengeSummary, Lifecycle
from challenge_bot.domain.memberships import (
    DiscoveryResult,
    EnrollmentDetails,
    MembershipStatus,
    MembershipTab,
    ParticipantEntry,
)
from challenge_bot.domain.stats import StatsAudience

button = keyboards.button


def _pagination(
    page: int, has_next: bool, build: Callable[[int], CallbackData]
) -> list[list[InlineKeyboardButton]]:
    row = []
    if page:
        row.append(button(texts.PREVIOUS_PAGE, build(page - 1)))
    if has_next:
        row.append(button(texts.NEXT_PAGE, build(page + 1)))
    return [row] if row else []


def _open(challenge_id: int) -> EnrollmentPanel:
    return EnrollmentPanel(action=EnrollmentAction.VIEW, challenge_id=challenge_id)


def search(
    results: list[DiscoveryResult], token: str, page: int, has_next: bool
) -> InlineKeyboardMarkup:
    rows = []
    for result in results:
        label = f"{challenge_texts.one_line(result.challenge.name)[:32]} · {result.code}"
        if result.full:
            label += f" · {strings.FULL}"
        rows.append([button(label, _open(result.challenge.id))])
    rows.extend(_pagination(page, has_next, lambda p: DiscoveryPage(token=token, page=p)))
    rows.append([keyboards.menu_button(MenuAction.FIND_CHALLENGE, label=strings.NEW_SEARCH)])
    rows.extend(keyboards.main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def my_challenges(
    summaries: list[ChallengeSummary], tab: MembershipTab, page: int, has_next: bool
) -> InlineKeyboardMarkup:
    rows = [
        [button(challenge_texts.one_line(item.name)[:50], _open(item.id))] for item in summaries
    ]
    rows.extend(_pagination(page, has_next, lambda p: MembershipPage(tab=tab, page=p)))
    rows.append(
        [button(label, MembershipPage(tab=item)) for item, label in strings.TAB_LABELS.items()]
    )
    rows.extend(keyboards.main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def detail(view: EnrollmentDetails) -> InlineKeyboardMarkup:
    summary = view.challenge.summary
    status = view.membership.status if view.membership else None
    rows = []
    if status == MembershipStatus.JOINED and summary.lifecycle == Lifecycle.ACTIVE:
        rows.append([button(strings.ACTIVITY_DASHBOARD, ProgressPanel(challenge_id=summary.id))])
    if status is not None:
        report_links = [
            button(
                stats_texts.PERSONAL,
                StatsPanel(challenge_id=summary.id, audience=StatsAudience.PERSONAL),
            )
        ]
        if status == MembershipStatus.JOINED:
            report_links.append(
                button(
                    stats_texts.TEAM,
                    StatsPanel(challenge_id=summary.id, audience=StatsAudience.TEAM),
                )
            )
        rows.append(report_links)
    if status == MembershipStatus.JOINED and summary.lifecycle in (
        Lifecycle.REGISTRATION,
        Lifecycle.ACTIVE,
        Lifecycle.COMPLETED,
        Lifecycle.CANCELLED,
    ):
        rows.append([button(strings.NOTIFICATIONS, ReminderPanel(challenge_id=summary.id))])
    if (
        not view.full
        and summary.lifecycle == Lifecycle.REGISTRATION
        and status in (None, MembershipStatus.WITHDRAWN)
    ):
        rows.append(
            [
                button(
                    strings.JOIN,
                    EnrollmentPanel(action=EnrollmentAction.JOIN, challenge_id=summary.id),
                )
            ]
        )
    if status == MembershipStatus.JOINED and summary.lifecycle in (
        Lifecycle.REGISTRATION,
        Lifecycle.ACTIVE,
    ):
        rows.append(
            [
                button(
                    strings.WITHDRAW,
                    EnrollmentPanel(action=EnrollmentAction.WITHDRAW, challenge_id=summary.id),
                )
            ]
        )
    rows.extend(keyboards.main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def privacy(challenge_id: int, token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                button(
                    strings.ACKNOWLEDGE,
                    EnrollmentChoice(action=EnrollmentDecision.PRIVACY, token=token),
                )
            ],
            [button(strings.BACK_TO_DETAILS, _open(challenge_id))],
        ]
    )


def back_to_detail(challenge_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[button(strings.BACK_TO_DETAILS, _open(challenge_id))]]
    )


def roster(
    summary: ChallengeSummary, entries: list[ParticipantEntry], page: int, has_next: bool
) -> InlineKeyboardMarkup:
    rows = []
    for entry in entries:
        name = challenge_texts.one_line(entry.display_name)[:24]
        actions = [
            button(
                f"{name} · {stats_texts.MEMBER}",
                StatsPanel(
                    challenge_id=summary.id,
                    audience=StatsAudience.MEMBER,
                    subject=entry.membership.id,
                ),
            )
        ]
        if (
            summary.lifecycle in (Lifecycle.REGISTRATION, Lifecycle.ACTIVE)
            and entry.membership.status == MembershipStatus.JOINED
        ):
            actions.append(
                button(
                    strings.REMOVE,
                    ProposeRemoval(challenge_id=summary.id, membership_id=entry.membership.id),
                )
            )
        rows.append(actions)
    rows.extend(_pagination(page, has_next, lambda p: RosterPage(challenge_id=summary.id, page=p)))
    rows.append(
        [
            button(
                challenge_texts.BACK_TO_CHALLENGE,
                ChallengePanel(action=PanelAction.VIEW, challenge_id=summary.id),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ending(pending: EndMembership, *, skip_reason: bool = False) -> InlineKeyboardMarkup:
    if skip_reason:
        label, action = strings.SKIP_REASON, EnrollmentDecision.SKIP_REASON
    else:
        label, action = texts.CONFIRM, EnrollmentDecision.END
    back: CallbackData = (
        RosterPage(challenge_id=pending.challenge_id)
        if pending.removal
        else _open(pending.challenge_id)
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [button(label, EnrollmentChoice(action=action, token=pending.token))],
            [button(texts.GO_BACK, back)],
        ]
    )
