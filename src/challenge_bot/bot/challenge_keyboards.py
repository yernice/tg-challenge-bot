from aiogram.types import InlineKeyboardMarkup

from challenge_bot.bot import challenge_texts as strings
from challenge_bot.bot import enrollment_texts, keyboards, stats_texts, texts
from challenge_bot.bot.callbacks import (
    ChallengeList,
    ChallengePanel,
    ConfirmChallenge,
    EditActivity,
    EditChallenge,
    InputChoice,
    PanelAction,
    ProposeChallenge,
    RosterPage,
    StatsPanel,
    WizardChoice,
)
from challenge_bot.bot.states import DraftPrompt
from challenge_bot.domain.challenges import (
    MAX_ACTIVITIES,
    ActivityField,
    ChallengeAction,
    ChallengeDetails,
    ChallengeField,
    ChallengeSummary,
    Lifecycle,
)
from challenge_bot.domain.stats import StatsAudience

button = keyboards.button


def challenge_list(
    summaries: list[ChallengeSummary], *, page: int, all_owners: bool, has_next: bool
) -> InlineKeyboardMarkup:
    rows = [
        [
            button(
                f"{strings.one_line(summary.name)[:40]} · "
                f"{strings.LIFECYCLE_LABELS[summary.lifecycle]}",
                ChallengePanel(action=PanelAction.VIEW, challenge_id=summary.id),
            )
        ]
        for summary in summaries
    ]
    navigation = []
    if page:
        navigation.append(
            button(texts.PREVIOUS_PAGE, ChallengeList(all_owners=all_owners, page=page - 1))
        )
    if has_next:
        navigation.append(
            button(texts.NEXT_PAGE, ChallengeList(all_owners=all_owners, page=page + 1))
        )
    if navigation:
        rows.append(navigation)
    return InlineKeyboardMarkup(
        inline_keyboard=[*rows, *keyboards.main_menu_link().inline_keyboard]
    )


def back_to_challenge(challenge_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                button(
                    strings.BACK_TO_CHALLENGE,
                    ChallengePanel(action=PanelAction.VIEW, challenge_id=challenge_id),
                )
            ]
        ]
    )


def review(challenge: ChallengeDetails) -> InlineKeyboardMarkup:
    challenge_id = challenge.summary.id
    lifecycle = challenge.summary.lifecycle
    rows = [
        [
            button(
                strings.one_line(activity.name)[:55],
                ChallengePanel(
                    action=PanelAction.ACTIVITY, challenge_id=challenge_id, activity_id=activity.id
                ),
            )
        ]
        for activity in challenge.activities
    ]
    if lifecycle == Lifecycle.DRAFT:
        if len(challenge.activities) < MAX_ACTIVITIES:
            rows.append(
                [
                    button(
                        strings.ADD_ACTIVITY,
                        ChallengePanel(action=PanelAction.ADD_ACTIVITY, challenge_id=challenge_id),
                    )
                ]
            )
        rows.extend(
            [button(label, EditChallenge(challenge_id=challenge_id, field=field))]
            for field, label in strings.CHALLENGE_FIELDS.items()
        )
        rows.append(
            [
                button(
                    strings.EDIT_DATES,
                    ChallengePanel(action=PanelAction.DATES, challenge_id=challenge_id),
                )
            ]
        )
        rows.append(
            [
                button(
                    strings.SAVE_DRAFT,
                    ChallengePanel(action=PanelAction.SAVE, challenge_id=challenge_id),
                ),
                button(
                    strings.PUBLISH,
                    ProposeChallenge(challenge_id=challenge_id, action=ChallengeAction.PUBLISH),
                ),
            ]
        )
        rows.append(
            [
                button(
                    strings.DELETE_DRAFT,
                    ProposeChallenge(challenge_id=challenge_id, action=ChallengeAction.DELETE),
                )
            ]
        )
    if lifecycle == Lifecycle.REGISTRATION:
        rows.append(
            [
                button(
                    strings.CAPACITY_INCREASE,
                    EditChallenge(challenge_id=challenge_id, field=ChallengeField.CAPACITY),
                )
            ]
        )
        rows.append(
            [
                button(
                    strings.ACTION_LABELS[ChallengeAction.ROTATE],
                    ProposeChallenge(challenge_id=challenge_id, action=ChallengeAction.ROTATE),
                )
            ]
        )
    if lifecycle in (Lifecycle.REGISTRATION, Lifecycle.ACTIVE):
        rows.append(
            [
                button(
                    strings.ACTION_LABELS[ChallengeAction.CANCEL],
                    ProposeChallenge(challenge_id=challenge_id, action=ChallengeAction.CANCEL),
                )
            ]
        )
    if lifecycle != Lifecycle.DRAFT:
        rows.append(
            [
                button(enrollment_texts.PARTICIPANTS, RosterPage(challenge_id=challenge_id)),
                button(
                    stats_texts.OWNER,
                    StatsPanel(challenge_id=challenge_id, audience=StatsAudience.OWNER),
                ),
            ]
        )
    rows.extend(keyboards.main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def activity_review(challenge: ChallengeDetails, activity_id: int) -> InlineKeyboardMarkup:
    challenge_id = challenge.summary.id
    rows = []
    if challenge.summary.lifecycle == Lifecycle.DRAFT:
        rows.extend(
            [
                button(
                    label,
                    EditActivity(challenge_id=challenge_id, activity_id=activity_id, field=field),
                )
            ]
            for field, label in strings.ACTIVITY_FIELDS.items()
        )
        rows.append(
            [
                button(
                    strings.ACTION_LABELS[ChallengeAction.REMOVE_ACTIVITY],
                    ProposeChallenge(
                        challenge_id=challenge_id,
                        action=ChallengeAction.REMOVE_ACTIVITY,
                        activity_id=activity_id,
                    ),
                )
            ]
        )
    rows.extend(back_to_challenge(challenge_id).inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def choices(prompt: DraftPrompt, timezone: str) -> dict[InputChoice, str]:
    kind = prompt.kind
    if kind.value == "description":
        return {InputChoice.SKIP: strings.SKIP}
    if kind is ChallengeField.TIMEZONE:
        return {InputChoice.DEFAULT: strings.USE_DEFAULT.format(timezone=timezone)}
    if kind is ActivityField.FREQUENCY:
        return {InputChoice.DAILY: "Daily", InputChoice.WEEKLY: "Weekly"}
    return {}


def input_keyboard(prompt: DraftPrompt, timezone: str) -> InlineKeyboardMarkup:
    rows = []
    options = choices(prompt, timezone)
    if options:
        rows.append(
            [
                button(label, WizardChoice(token=prompt.token, choice=choice))
                for choice, label in options.items()
            ]
        )
    if prompt.activity_id:
        rows.append(
            [
                button(
                    strings.BACK_TO_ACTIVITY,
                    ChallengePanel(
                        action=PanelAction.ACTIVITY,
                        challenge_id=prompt.challenge_id,
                        activity_id=prompt.activity_id,
                    ),
                )
            ]
        )
    elif prompt.challenge_id:
        rows.extend(back_to_challenge(prompt.challenge_id).inline_keyboard)
    else:
        rows.extend(keyboards.main_menu_link().inline_keyboard)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm(challenge_id: int, token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [button(texts.CONFIRM, ConfirmChallenge(token=token))],
            *back_to_challenge(challenge_id).inline_keyboard,
        ]
    )
