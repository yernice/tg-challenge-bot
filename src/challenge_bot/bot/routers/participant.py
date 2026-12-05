from dataclasses import replace
from secrets import token_urlsafe

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from challenge_bot.bot import challenge_texts, keyboards
from challenge_bot.bot import enrollment_keyboards as keys
from challenge_bot.bot import enrollment_texts as strings
from challenge_bot.bot.callbacks import (
    ENROLLMENT_MENU_ACTIONS,
    DiscoveryPage,
    EnrollmentAction,
    EnrollmentChoice,
    EnrollmentDecision,
    EnrollmentPanel,
    MembershipPage,
    MenuAction,
    MenuCallback,
    ProposeRemoval,
    RosterPage,
)
from challenge_bot.bot.render import answer_panel, update_panel
from challenge_bot.bot.routers.progress import dashboard_panel
from challenge_bot.bot.states import EndMembership, EnrollmentInput, JoinPrompt, SearchSession
from challenge_bot.domain.challenges import Lifecycle
from challenge_bot.domain.memberships import (
    EnrollmentError,
    EnrollmentErrorReason,
    MembershipStatus,
    MembershipTab,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.memberships import MembershipService, validate_removal_reason
from challenge_bot.services.progress import ProgressService
from challenge_bot.services.users import UserService

type Panel = tuple[str, InlineKeyboardMarkup]


def create_router() -> Router:
    router = Router(name=__name__)
    router.callback_query.register(menu, MenuCallback.filter(F.action.in_(ENROLLMENT_MENU_ACTIONS)))
    router.callback_query.register(search_page, DiscoveryPage.filter())
    router.callback_query.register(my_page, MembershipPage.filter())
    router.callback_query.register(open_challenge, EnrollmentPanel.filter())
    router.callback_query.register(roster, RosterPage.filter())
    router.callback_query.register(propose_removal, ProposeRemoval.filter())
    router.callback_query.register(choose, EnrollmentChoice.filter())
    router.message.register(search_input, EnrollmentInput.search, F.text)
    router.message.register(access_input, EnrollmentInput.access_code, F.text)
    router.message.register(removal_reason, EnrollmentInput.removal_reason, F.text)
    return router


async def menu(
    callback: CallbackQuery,
    callback_data: MenuCallback,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
    users: UserService,
    progress: ProgressService,
) -> None:
    actor = callback.from_user.id
    if callback_data.action == MenuAction.FIND_CHALLENGE:
        await users.require_access(actor, Role.PARTICIPANT)
        await state.clear()
        await state.set_state(EnrollmentInput.search)
        panel = strings.SEARCH_PROMPT, keyboards.main_menu_link()
    else:
        challenge_id = await progress.single_active(actor)
        if challenge_id is not None:
            panel = await dashboard_panel(progress, actor, challenge_id)
        else:
            panel = await _my_challenges(memberships, actor, MembershipTab.UPCOMING, 0)
        await state.clear()
    await update_panel(callback, bot, *panel)


async def search_input(message: Message, state: FSMContext, memberships: MembershipService) -> None:
    if message.from_user is None or message.text is None:
        return
    search = SearchSession(token_urlsafe(12), message.text.strip())
    text, keyboard = await _search(memberships, message.from_user.id, search, 0)
    await state.set_state(None)
    await state.set_data({"enrollment_search": search})
    await message.answer(text, reply_markup=keyboard)


async def search_page(
    callback: CallbackQuery,
    callback_data: DiscoveryPage,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
) -> None:
    search = (await state.get_data()).get("enrollment_search")
    if not isinstance(search, SearchSession) or search.token != callback_data.token:
        await callback.answer(strings.STALE, show_alert=True)
        return
    await update_panel(
        callback,
        bot,
        *await _search(memberships, callback.from_user.id, search, callback_data.page),
    )


async def _search(
    memberships: MembershipService, actor: int, search: SearchSession, page: int
) -> Panel:
    results, has_next = await memberships.search(actor, search.query, page)
    text = f"{strings.FIND} · {page + 1}" if results else strings.SEARCH_EMPTY
    return text, keys.search(results, search.token, page, has_next)


async def my_page(
    callback: CallbackQuery,
    callback_data: MembershipPage,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
) -> None:
    panel = await _my_challenges(
        memberships, callback.from_user.id, callback_data.tab, callback_data.page
    )
    await state.clear()
    await update_panel(callback, bot, *panel)


async def _my_challenges(
    memberships: MembershipService, actor: int, tab: MembershipTab, page: int
) -> Panel:
    results, has_next = await memberships.my_challenges(actor, tab, page)
    title = f"{strings.MY_CHALLENGES} · {strings.TAB_LABELS[tab]}"
    text = f"{title} · {page + 1}" if results else f"{title}\n{strings.MY_EMPTY}"
    return text, keys.my_challenges(results, tab, page, has_next)


async def open_challenge(
    callback: CallbackQuery,
    callback_data: EnrollmentPanel,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
    progress: ProgressService,
) -> None:
    actor, challenge_id = callback.from_user.id, callback_data.challenge_id
    match callback_data.action:
        case EnrollmentAction.VIEW | EnrollmentAction.DETAILS:
            view = await memberships.details(actor, challenge_id=challenge_id)
            await state.clear()
            if (
                callback_data.action == EnrollmentAction.VIEW
                and view.challenge.summary.lifecycle == Lifecycle.ACTIVE
                and view.membership is not None
                and view.membership.status == MembershipStatus.JOINED
            ):
                panel = await dashboard_panel(progress, actor, challenge_id)
            else:
                panel = strings.details(view), keys.detail(view)
        case EnrollmentAction.JOIN:
            version = await memberships.join_offer(actor, challenge_id)
            prompt = JoinPrompt(token_urlsafe(12), challenge_id, version)
            await state.set_state(EnrollmentInput.privacy)
            await state.set_data({"join_prompt": prompt})
            panel = (
                f"{strings.PRIVACY}\n\n{strings.REMINDER_POLICY}\n\n{strings.PRIVACY_ACK}",
                keys.privacy(challenge_id, prompt.token),
            )
        case EnrollmentAction.WITHDRAW:
            view = await memberships.details(actor, challenge_id=challenge_id)
            member = view.membership
            if member is None or member.status != MembershipStatus.JOINED:
                raise EnrollmentError(EnrollmentErrorReason.NOT_JOINED)
            if view.challenge.summary.lifecycle not in (Lifecycle.REGISTRATION, Lifecycle.ACTIVE):
                raise EnrollmentError(EnrollmentErrorReason.READ_ONLY)
            pending = EndMembership(
                token_urlsafe(12),
                challenge_id,
                member.id,
                member.revision,
                challenge_texts.one_line(view.challenge.summary.name),
            )
            panel = await _ask_confirmation(state, pending)
    await update_panel(callback, bot, *panel)


async def access_input(message: Message, state: FSMContext, memberships: MembershipService) -> None:
    if message.from_user is None or message.text is None:
        return
    prompt = (await state.get_data()).get("join_prompt")
    if not isinstance(prompt, JoinPrompt):
        await state.clear()
        await message.answer(strings.STALE)
        return
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    actor = message.from_user.id
    await memberships.join(
        actor, prompt.challenge_id, message.text, version=prompt.password_version
    )
    await state.clear()
    view = await memberships.details(actor, challenge_id=prompt.challenge_id)
    await answer_panel(message, strings.details(view, strings.JOINED), keys.detail(view))


async def roster(
    callback: CallbackQuery,
    callback_data: RosterPage,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
) -> None:
    panel = await _roster(
        memberships, callback.from_user.id, callback_data.challenge_id, callback_data.page
    )
    await state.clear()
    await update_panel(callback, bot, *panel)


async def _roster(
    memberships: MembershipService, actor: int, challenge_id: int, page: int, lead: str = ""
) -> Panel:
    summary, entries, has_next = await memberships.roster(actor, challenge_id, page)
    lines = [f"{strings.PARTICIPANTS} · {challenge_texts.one_line(summary.name)}"]
    if lead:
        lines.insert(0, lead)
    if entries:
        lines.extend(
            f"{challenge_texts.one_line(person.display_name)} · {person.telegram_id} "
            f"· {strings.STATUS_LABELS[person.membership.status]}"
            for person in entries
        )
    else:
        lines.append(strings.ROSTER_EMPTY)
    return "\n".join(lines), keys.roster(summary, entries, page, has_next)


async def propose_removal(
    callback: CallbackQuery,
    callback_data: ProposeRemoval,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
) -> None:
    entry = await memberships.removal_offer(
        callback.from_user.id, callback_data.challenge_id, callback_data.membership_id
    )
    pending = EndMembership(
        token_urlsafe(12),
        callback_data.challenge_id,
        entry.membership.id,
        entry.membership.revision,
        challenge_texts.one_line(entry.display_name),
        removal=True,
    )
    await state.set_state(EnrollmentInput.removal_reason)
    await state.set_data({"pending_end": pending})
    await update_panel(callback, bot, strings.REMOVE_REASON, keys.ending(pending, skip_reason=True))


async def removal_reason(
    message: Message, state: FSMContext, memberships: MembershipService
) -> None:
    if message.from_user is None or message.text is None:
        return
    pending = (await state.get_data()).get("pending_end")
    if not isinstance(pending, EndMembership) or not pending.removal:
        await state.clear()
        await message.answer(strings.STALE)
        return
    text, keyboard = await _finish_reason(
        state, memberships, message.from_user.id, pending, message.text
    )
    await message.answer(text, reply_markup=keyboard)


async def _finish_reason(
    state: FSMContext,
    memberships: MembershipService,
    actor: int,
    pending: EndMembership,
    reason: str,
) -> Panel:
    entry = await memberships.removal_offer(actor, pending.challenge_id, pending.membership_id)
    if entry.membership.revision != pending.revision:
        raise EnrollmentError(EnrollmentErrorReason.STALE)
    return await _ask_confirmation(
        state, replace(pending, token=token_urlsafe(12), reason=validate_removal_reason(reason))
    )


async def _ask_confirmation(state: FSMContext, pending: EndMembership) -> Panel:
    await state.set_state(EnrollmentInput.confirm_end)
    await state.set_data({"pending_end": pending})
    return (
        strings.confirmation(pending.subject, removal=pending.removal, reason=pending.reason),
        keys.ending(pending),
    )


async def choose(
    callback: CallbackQuery,
    callback_data: EnrollmentChoice,
    bot: Bot,
    state: FSMContext,
    memberships: MembershipService,
) -> None:
    actor, action = callback.from_user.id, callback_data.action
    data = await state.get_data()
    current = await state.get_state()
    if action == EnrollmentDecision.PRIVACY:
        prompt = data.get("join_prompt")
        if (
            current != EnrollmentInput.privacy.state
            or not isinstance(prompt, JoinPrompt)
            or prompt.token != callback_data.token
        ):
            await callback.answer(strings.STALE, show_alert=True)
            return
        await memberships.join_offer(actor, prompt.challenge_id, prompt.password_version)
        await state.set_state(EnrollmentInput.access_code)
        panel = strings.CODE_PROMPT, keys.back_to_detail(prompt.challenge_id)
    else:
        pending = data.get("pending_end")
        if not isinstance(pending, EndMembership) or pending.token != callback_data.token:
            await callback.answer(strings.STALE, show_alert=True)
            return
        if (
            action == EnrollmentDecision.SKIP_REASON
            and current == EnrollmentInput.removal_reason.state
        ):
            panel = await _finish_reason(state, memberships, actor, pending, "")
        elif action == EnrollmentDecision.END and current == EnrollmentInput.confirm_end.state:
            await state.clear()
            panel = await _end_membership(memberships, actor, pending)
        else:
            await callback.answer(strings.STALE, show_alert=True)
            return
    await update_panel(callback, bot, *panel)


async def _end_membership(
    memberships: MembershipService, actor: int, pending: EndMembership
) -> Panel:
    challenge_id, membership_id, revision = (
        pending.challenge_id,
        pending.membership_id,
        pending.revision,
    )
    if pending.removal:
        await memberships.remove(actor, challenge_id, membership_id, revision, pending.reason)
        return await _roster(memberships, actor, challenge_id, 0, strings.REMOVED)
    await memberships.withdraw(actor, challenge_id, membership_id, revision)
    view = await memberships.details(actor, challenge_id=challenge_id)
    return strings.details(view, strings.WITHDRAWN), keys.detail(view)
