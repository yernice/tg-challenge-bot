from dataclasses import dataclass, replace
from secrets import token_urlsafe

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from challenge_bot.bot import challenge_keyboards as keys
from challenge_bot.bot import challenge_texts as strings
from challenge_bot.bot import keyboards, texts
from challenge_bot.bot.callbacks import (
    CHALLENGE_MENU_ACTIONS,
    ChallengeList,
    ChallengePanel,
    ConfirmChallenge,
    EditActivity,
    EditChallenge,
    InputChoice,
    MenuAction,
    MenuCallback,
    PanelAction,
    ProposeChallenge,
    WizardChoice,
)
from challenge_bot.bot.render import answer_panel, update_panel
from challenge_bot.bot.states import (
    ChallengeInput,
    DraftPrompt,
    PendingChallengeAction,
    WizardFlow,
)
from challenge_bot.domain.challenges import (
    MAX_ACTIVITIES,
    ActivityField,
    ChallengeAction,
    ChallengeDetails,
    ChallengeError,
    ChallengeErrorReason,
    ChallengeField,
    Lifecycle,
    parse_activity_field,
    parse_date,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.users import UserService


@dataclass(frozen=True, slots=True)
class Screen:
    text: str
    keyboard: InlineKeyboardMarkup


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(
        menu_action, MenuCallback.filter(F.action.in_(CHALLENGE_MENU_ACTIONS))
    )
    router.callback_query.register(list_challenges, ChallengeList.filter())
    router.callback_query.register(challenge_panel, ChallengePanel.filter())
    router.callback_query.register(edit_challenge, EditChallenge.filter())
    router.callback_query.register(edit_activity, EditActivity.filter())
    router.callback_query.register(propose_change, ProposeChallenge.filter())
    router.callback_query.register(confirm_change, ConfirmChallenge.filter())
    router.callback_query.register(select_input, WizardChoice.filter())
    router.message.register(read_input, ChallengeInput.value, F.text)
    return router


async def menu_action(
    callback: CallbackQuery,
    callback_data: MenuCallback,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
    users: UserService,
) -> None:
    if callback_data.action == MenuAction.CREATE_CHALLENGE:
        await users.require_access(callback.from_user.id, Role.CHALLENGER)
        screen = await _prompt(
            state,
            DraftPrompt("", WizardFlow.CREATE, ChallengeField.NAME),
            challenges.default_timezone,
        )
    else:
        screen = await _challenge_list(
            challenges,
            callback.from_user.id,
            all_owners=callback_data.action == MenuAction.ALL_CHALLENGES,
            page=0,
        )
        await state.clear()
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def list_challenges(
    callback: CallbackQuery,
    callback_data: ChallengeList,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    screen = await _challenge_list(
        challenges,
        callback.from_user.id,
        all_owners=callback_data.all_owners,
        page=callback_data.page,
    )
    await state.clear()
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def _challenge_list(
    challenges: ChallengeService, actor_id: int, *, all_owners: bool, page: int
) -> Screen:
    summaries, has_next = await challenges.list_challenges(
        actor_id, all_owners=all_owners, page=page
    )
    title = strings.ALL_CHALLENGES if all_owners else strings.OWN_CHALLENGES
    text = f"{title}\nPage {page + 1}" if summaries else f"{title}\n{strings.EMPTY_LIST}"
    return Screen(
        text, keys.challenge_list(summaries, page=page, all_owners=all_owners, has_next=has_next)
    )


async def challenge_panel(
    callback: CallbackQuery,
    callback_data: ChallengePanel,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    challenge_id = callback_data.challenge_id
    challenge = await challenges.get_challenge(callback.from_user.id, challenge_id)
    match callback_data.action:
        case PanelAction.VIEW:
            username = await _bot_username(bot) if challenge.code else None
            screen = _review(challenge, username=username)
        case PanelAction.ACTIVITY:
            screen = _activity(challenge, callback_data.activity_id)
        case PanelAction.ADD_ACTIVITY:
            _draft_only(challenge)
            if len(challenge.activities) >= MAX_ACTIVITIES:
                raise ChallengeError(ChallengeErrorReason.MAX_ACTIVITIES)
            screen = await _prompt(
                state,
                DraftPrompt("", WizardFlow.ADD_ACTIVITY, ActivityField.NAME, challenge_id),
                challenges.default_timezone,
            )
            await update_panel(callback, bot, screen.text, screen.keyboard)
            return
        case PanelAction.DATES:
            _draft_only(challenge)
            screen = await _prompt(
                state,
                DraftPrompt("", WizardFlow.EDIT_DATES, ChallengeField.START_DATE, challenge_id),
                challenges.default_timezone,
            )
            await update_panel(callback, bot, screen.text, screen.keyboard)
            return
        case PanelAction.SAVE:
            _draft_only(challenge)
            screen = Screen(strings.DRAFT_SAVED, keys.back_to_challenge(challenge_id))
    await state.clear()
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def edit_challenge(
    callback: CallbackQuery,
    callback_data: EditChallenge,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    challenge_id, kind = callback_data.challenge_id, callback_data.field
    challenge = await challenges.get_challenge(callback.from_user.id, challenge_id)
    capacity_increase = (
        kind == ChallengeField.CAPACITY and challenge.summary.lifecycle == Lifecycle.REGISTRATION
    )
    if not capacity_increase:
        _draft_only(challenge)
    screen = await _prompt(
        state, DraftPrompt("", WizardFlow.EDIT, kind, challenge_id), challenges.default_timezone
    )
    text = (
        strings.INCREASE_PROMPT.format(capacity=challenge.capacity)
        if capacity_increase
        else screen.text
    )
    await update_panel(callback, bot, text, screen.keyboard)


async def edit_activity(
    callback: CallbackQuery,
    callback_data: EditActivity,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    challenge = await challenges.get_challenge(callback.from_user.id, callback_data.challenge_id)
    _draft_only(challenge)
    challenge.activity(callback_data.activity_id)
    screen = await _prompt(
        state,
        DraftPrompt(
            "",
            WizardFlow.EDIT_ACTIVITY,
            callback_data.field,
            callback_data.challenge_id,
            callback_data.activity_id,
        ),
        challenges.default_timezone,
    )
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def propose_change(
    callback: CallbackQuery,
    callback_data: ProposeChallenge,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    challenge_id, action = callback_data.challenge_id, callback_data.action
    challenge = await challenges.preview_action(callback.from_user.id, challenge_id, action)
    activity = (
        challenge.activity(callback_data.activity_id)
        if action == ChallengeAction.REMOVE_ACTIVITY
        else None
    )
    pending = PendingChallengeAction(
        token_urlsafe(12), challenge_id, challenge.revision, action, activity.id if activity else 0
    )
    await state.set_state(ChallengeInput.confirm)
    await state.set_data({"challenge_confirmation": pending})
    await update_panel(
        callback,
        bot,
        strings.confirmation(action, challenge, activity),
        keys.confirm(challenge_id, pending.token),
    )


async def confirm_change(
    callback: CallbackQuery,
    callback_data: ConfirmChallenge,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    pending = (await state.get_data()).get("challenge_confirmation")
    if not isinstance(pending, PendingChallengeAction) or pending.token != callback_data.token:
        await callback.answer(texts.EXPIRED_CONFIRMATION, show_alert=True)
        return
    await state.clear()
    actor, challenge_id, revision = callback.from_user.id, pending.challenge_id, pending.revision
    match pending.action:
        case ChallengeAction.PUBLISH | ChallengeAction.ROTATE:
            username = await _bot_username(bot)
            rotated = pending.action == ChallengeAction.ROTATE
            result = await challenges.publish(actor, challenge_id, revision, rotate=rotated)
            screen = Screen(
                strings.publication(result, username, rotated=rotated),
                keys.back_to_challenge(challenge_id),
            )
        case ChallengeAction.CANCEL:
            challenge = await challenges.cancel(actor, challenge_id, revision)
            screen = _review(challenge, lead=strings.CHALLENGE_CANCELLED)
        case ChallengeAction.DELETE:
            await challenges.delete_draft(actor, challenge_id, revision)
            screen = Screen(strings.DRAFT_DELETED, keyboards.main_menu_link())
        case ChallengeAction.REMOVE_ACTIVITY:
            challenge = await challenges.remove_activity(
                actor, challenge_id, pending.activity_id, revision
            )
            screen = _review(challenge, lead=strings.ACTIVITY_REMOVED)
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def select_input(
    callback: CallbackQuery,
    callback_data: WizardChoice,
    bot: Bot,
    state: FSMContext,
    challenges: ChallengeService,
) -> None:
    prompt = (await state.get_data()).get("challenge_prompt")
    timezone = challenges.default_timezone
    if (
        not isinstance(prompt, DraftPrompt)
        or prompt.token != callback_data.token
        or callback_data.choice not in keys.choices(prompt, timezone)
    ):
        await callback.answer(strings.STALE_INPUT, show_alert=True)
        return
    values = {
        InputChoice.SKIP: "",
        InputChoice.DEFAULT: timezone,
        InputChoice.DAILY: "DAILY",
        InputChoice.WEEKLY: "WEEKLY",
    }
    screen = await _accept(
        challenges, state, callback.from_user.id, prompt, values[callback_data.choice]
    )
    await update_panel(callback, bot, screen.text, screen.keyboard)


async def read_input(message: Message, state: FSMContext, challenges: ChallengeService) -> None:
    if message.from_user is None or message.text is None:
        return
    prompt = (await state.get_data()).get("challenge_prompt")
    if not isinstance(prompt, DraftPrompt):
        await state.clear()
        await message.answer(strings.STALE_INPUT)
        return
    screen = await _accept(challenges, state, message.from_user.id, prompt, message.text)
    await answer_panel(message, screen.text, screen.keyboard)


async def _accept(
    challenges: ChallengeService,
    state: FSMContext,
    actor: int,
    prompt: DraftPrompt,
    value: str,
) -> Screen:
    kind, challenge_id, timezone = prompt.kind, prompt.challenge_id, challenges.default_timezone
    match prompt.flow:
        case WizardFlow.CREATE:
            assert isinstance(kind, ChallengeField)
            if kind == ChallengeField.NAME:
                challenge = await challenges.create_draft(actor, value)
            else:
                challenge = await challenges.set_field(actor, challenge_id, kind, value)
            fields = list(ChallengeField)
            index = fields.index(kind)
            if index + 1 < len(fields):
                return await _prompt(
                    state,
                    replace(prompt, kind=fields[index + 1], challenge_id=challenge.summary.id),
                    timezone,
                )
            if not challenge.activities:
                return await _prompt(
                    state,
                    DraftPrompt("", WizardFlow.ADD_ACTIVITY, ActivityField.NAME, challenge_id),
                    timezone,
                )
        case WizardFlow.EDIT:
            assert isinstance(kind, ChallengeField)
            challenge = await challenges.set_field(actor, challenge_id, kind, value)
        case WizardFlow.EDIT_DATES:
            if kind is ChallengeField.START_DATE:
                _draft_only(await challenges.get_challenge(actor, challenge_id))
                start = parse_date(value.strip()).isoformat()
                return await _prompt(
                    state,
                    replace(prompt, kind=ChallengeField.END_DATE, new_start_date=start),
                    timezone,
                )
            assert prompt.new_start_date is not None
            challenge = await challenges.set_dates(
                actor, challenge_id, prompt.new_start_date, value
            )
        case WizardFlow.EDIT_ACTIVITY:
            assert isinstance(kind, ActivityField)
            challenge = await challenges.edit_activity(
                actor, challenge_id, prompt.activity_id, kind, value
            )
            await state.clear()
            return _activity(challenge, prompt.activity_id)
        case WizardFlow.ADD_ACTIVITY:
            assert isinstance(kind, ActivityField)
            challenge = await challenges.get_challenge(actor, challenge_id)
            _draft_only(challenge)
            parsed = parse_activity_field(kind, value)
            if kind == ActivityField.NAME and isinstance(parsed, str):
                if any(
                    activity.name.casefold() == parsed.casefold()
                    for activity in challenge.activities
                ):
                    raise ChallengeError(ChallengeErrorReason.DUPLICATE_ACTIVITY)
            values = {**prompt.activity_fields, kind: value}
            fields = list(ActivityField)
            index = fields.index(kind)
            if index + 1 < len(fields):
                return await _prompt(
                    state, replace(prompt, kind=fields[index + 1], activity_fields=values), timezone
                )
            challenge = await challenges.add_activity(actor, challenge_id, values)
    await state.clear()
    return _review(challenge)


async def _prompt(state: FSMContext, prompt: DraftPrompt, timezone: str) -> Screen:
    prompt = replace(prompt, token=token_urlsafe(12))
    await state.set_state(ChallengeInput.value)
    await state.set_data({"challenge_prompt": prompt})
    text = (
        strings.ACTIVITY_PROMPTS[prompt.kind]
        if isinstance(prompt.kind, ActivityField)
        else strings.CHALLENGE_PROMPTS[prompt.kind]
    )
    return Screen(text, keys.input_keyboard(prompt, timezone))


def _review(challenge: ChallengeDetails, *, username: str | None = None, lead: str = "") -> Screen:
    text = strings.details(challenge, username)
    return Screen(f"{lead}\n\n{text}" if lead else text, keys.review(challenge))


def _activity(challenge: ChallengeDetails, activity_id: int) -> Screen:
    return Screen(
        strings.activity_details(challenge.activity(activity_id)),
        keys.activity_review(challenge, activity_id),
    )


def _draft_only(challenge: ChallengeDetails) -> None:
    if challenge.summary.lifecycle != Lifecycle.DRAFT:
        raise ChallengeError(ChallengeErrorReason.DRAFT_ONLY)


async def _bot_username(bot: Bot) -> str:
    user = await bot.me()
    assert user.username is not None
    return user.username
