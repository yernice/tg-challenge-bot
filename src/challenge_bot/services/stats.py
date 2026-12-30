from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from challenge_bot.db.enrollment import EnrollmentRepository
from challenge_bot.db.models import Membership
from challenge_bot.db.repositories import ChallengesRepository
from challenge_bot.db.stats import MemberTotals, PeriodKey, StatsRepository
from challenge_bot.domain.challenges import ChallengeSummary, Frequency, Lifecycle
from challenge_bot.domain.memberships import MembershipStatus
from challenge_bot.domain.periods import Period
from challenge_bot.domain.stats import (
    MIN_TEAM_SIZE,
    ActivityStats,
    CalendarMonth,
    Completion,
    Goal,
    History,
    HistoryRow,
    PeriodStatus,
    PersonalTotal,
    Report,
    ReportScope,
    StatsAudience,
    StatsError,
    StatsErrorReason,
    TeamTotal,
    choose_month,
    cohort,
    forecast,
    period_bounds,
    periods,
    team_total,
)
from challenge_bot.domain.users import Role
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.users import UserService, utc_now

PAGE_SIZE = 10
OWNER_AUDIENCES = (StatsAudience.OWNER, StatsAudience.MEMBER)
TERMINAL = (Lifecycle.CANCELLED, Lifecycle.COMPLETED)


@dataclass(frozen=True, slots=True)
class ReportContext:
    repository: StatsRepository
    summary: ChallengeSummary
    goals: tuple[Goal, ...]
    start: date
    end: date
    zone: ZoneInfo
    observed_at: datetime
    member: Membership | None
    member_name: str | None

    @property
    def today(self) -> date:
        return self.observed_at.astimezone(self.zone).date()


class StatsService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        users: UserService,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._users = users
        self._clock = clock

    async def report(
        self,
        actor: int,
        challenge_id: int,
        audience: StatsAudience,
        scope: ReportScope = ReportScope.CURRENT,
        *,
        month: date | None = None,
        member_id: int | None = None,
    ) -> Report:
        async with self._context(actor, audience, challenge_id, member_id) as ctx:
            if scope == ReportScope.CURRENT and (
                ctx.summary.lifecycle in TERMINAL
                or (ctx.member is not None and ctx.member.status != MembershipStatus.JOINED)
            ):
                scope = ReportScope.CHALLENGE
            selection = (
                choose_month(ctx.start, ctx.end, ctx.today, month)
                if scope == ReportScope.MONTH
                else None
            )
            forecast_month = (
                CalendarMonth(ctx.today.replace(day=1)) if scope == ReportScope.CURRENT else None
            )
            team = audience in (StatsAudience.TEAM, StatsAudience.OWNER)
            minimum = MIN_TEAM_SIZE if audience == StatsAudience.TEAM else 0
            members = await ctx.repository.members(ctx.summary.id) if team else [ctx.member]
            roster = _roster(member for member in members if member is not None)
            joined = _joined(member for member in members if member is not None)
            schedule = {
                frequency: periods(ctx.start, ctx.end, frequency) for frequency in Frequency
            }
            period_goals = {
                goal.id: replace(
                    goal, target=goal.minimum_per_period(len(schedule[goal.frequency]))
                )
                for goal in ctx.goals
            }
            closed = {
                frequency: [
                    period
                    for period in timeline
                    if period.end_exclusive <= ctx.today
                    and (selection is None or selection.month.contains_end(period))
                ]
                if scope != ReportScope.CURRENT
                else []
                for frequency, timeline in schedule.items()
            }
            current = {
                frequency: next(
                    (
                        period
                        for period in timeline
                        if period.start <= ctx.today < period.end_exclusive
                    ),
                    None,
                )
                if ctx.summary.lifecycle == Lifecycle.ACTIVE
                else None
                for frequency, timeline in schedule.items()
            }
            keys: set[PeriodKey] = (
                set()
                if team
                else {
                    (goal.id, period.start)
                    for goal in ctx.goals
                    for period in closed[goal.frequency]
                }
            )
            for goal in ctx.goals:
                period = current[goal.frequency]
                if period is not None and joined:
                    keys.add((goal.id, period.start))
            member_id = ctx.member.id if not team and ctx.member is not None else None
            totals = await ctx.repository.totals(
                ctx.summary.id,
                sorted(keys),
                ctx.observed_at,
                member_id=member_id,
            )
            challenge_totals = await ctx.repository.challenge_totals(
                ctx.summary.id, ctx.observed_at, member_id=member_id
            )
            eligible = {
                period: cohort(period, ctx.zone, ctx.observed_at, roster)
                for period in {period for timeline in closed.values() for period in timeline}
            }
            completed = (
                await ctx.repository.completions(
                    ctx.summary.id,
                    [
                        (
                            goal.id,
                            period.start,
                            *period_bounds(period, ctx.zone),
                            period_goals[goal.id].target,
                        )
                        for goal in ctx.goals
                        for period in closed[goal.frequency]
                        if len(eligible[period]) >= minimum
                    ],
                    ctx.observed_at,
                )
                if team
                else {}
            )
            lines = []
            for goal in ctx.goals:
                period = current[goal.frequency]
                amounts = challenge_totals.get(goal.id, {})
                if team:
                    challenge_total = _visible_team(goal, joined, amounts, minimum)
                    line = _team_line(
                        period_goals[goal.id],
                        period,
                        closed[goal.frequency],
                        schedule[goal.frequency],
                        totals,
                        eligible,
                        joined,
                        ctx.today,
                        forecast_month,
                        completed=completed,
                        minimum=minimum,
                    )
                else:
                    assert ctx.member is not None
                    challenge_total = PersonalTotal(amounts.get(ctx.member.id, 0), goal.target)
                    line = _personal_line(
                        period_goals[goal.id],
                        period,
                        closed[goal.frequency],
                        schedule[goal.frequency],
                        totals,
                        eligible,
                        ctx.member,
                        ctx.today,
                        forecast_month,
                    )
                remaining = line.forecast
                if remaining is not None and challenge_total is not None:
                    remaining = min(remaining, challenge_total.remaining)
                lines.append(
                    replace(line, goal=goal, forecast=remaining, challenge_total=challenge_total)
                )
            last = (
                await ctx.repository.last_activity(ctx.member.id, ctx.observed_at)
                if audience == StatsAudience.MEMBER and ctx.member is not None
                else None
            )
            return Report(
                ctx.summary,
                scope,
                tuple(lines),
                selection,
                forecast_month,
                ctx.member.status if ctx.member is not None else None,
                ctx.member_name,
                last,
            )

    async def history(
        self, actor: int, key: int, activity_id: int, audience: StatsAudience, page: int
    ) -> History:
        challenge_id, member_id = (None, key) if audience == StatsAudience.MEMBER else (key, None)
        async with self._context(actor, audience, challenge_id, member_id) as ctx:
            goal = next((goal for goal in ctx.goals if goal.id == activity_id), None)
            if goal is None:
                raise StatsError(StatsErrorReason.UNAVAILABLE)
            team = audience in (StatsAudience.TEAM, StatsAudience.OWNER)
            members = await ctx.repository.members(ctx.summary.id) if team else [ctx.member]
            roster = _roster(member for member in members if member is not None)
            joined = _joined(member for member in members if member is not None)
            schedule = periods(ctx.start, ctx.end, goal.frequency)
            period_goal = replace(goal, target=goal.minimum_per_period(len(schedule)))
            timeline = []
            for period in reversed(schedule):
                if period.start > ctx.today:
                    continue
                if period.end_exclusive <= ctx.today:
                    status = PeriodStatus.CLOSED
                elif ctx.summary.lifecycle == Lifecycle.CANCELLED:
                    status = PeriodStatus.INTERRUPTED
                else:
                    status = PeriodStatus.OPEN
                eligible = (
                    joined
                    if status == PeriodStatus.OPEN and (team or joined)
                    else cohort(period, ctx.zone, ctx.observed_at, roster)
                )
                if eligible or team:
                    timeline.append((period, status, eligible))
            offset = page * PAGE_SIZE
            visible = timeline[offset : offset + PAGE_SIZE]
            totals = await ctx.repository.totals(
                ctx.summary.id,
                [(goal.id, period.start) for period, _, _ in visible],
                ctx.observed_at,
                member_id=ctx.member.id if not team and ctx.member is not None else None,
            )
            rows = []
            for period, status, eligible in visible:
                amounts = totals.get((goal.id, period.start), {})
                total: PersonalTotal | TeamTotal | None
                if team:
                    minimum = MIN_TEAM_SIZE if audience == StatsAudience.TEAM else 0
                    total = _visible_team(period_goal, eligible, amounts, minimum)
                else:
                    assert ctx.member is not None
                    total = PersonalTotal(amounts.get(ctx.member.id, 0), period_goal.target)
                rows.append(HistoryRow(period, status, total))
            return History(
                ctx.summary, goal, tuple(rows), len(timeline) > offset + PAGE_SIZE, ctx.member_name
            )

    @asynccontextmanager
    async def _context(
        self, actor: int, audience: StatsAudience, challenge_id: int | None, member_id: int | None
    ) -> AsyncIterator[ReportContext]:
        now = self._clock()
        async with self._sessions.begin() as session:
            # Keep the membership census and event totals on the same read snapshot.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            is_owner_view = audience in OWNER_AUDIENCES
            user_id, role = await self._users.authorize_actor(
                session, actor, Role.CHALLENGER if is_owner_view else Role.PARTICIPANT
            )
            repository = StatsRepository(session)
            member: Membership | None = None
            member_name: str | None = None
            if audience == StatsAudience.MEMBER:
                pair = await repository.member(member_id) if member_id is not None else None
                if pair is None:
                    raise StatsError(StatsErrorReason.UNAVAILABLE)
                member, member_name = pair
                if challenge_id is not None and member.challenge_id != challenge_id:
                    raise StatsError(StatsErrorReason.UNAVAILABLE)
                challenge_id = member.challenge_id
            if challenge_id is None:
                raise StatsError(StatsErrorReason.UNAVAILABLE)
            challenges = ChallengesRepository(session)
            challenge = await challenges.get(challenge_id)
            if challenge is None or challenge.start_date is None or challenge.end_date is None:
                raise StatsError(StatsErrorReason.UNAVAILABLE)
            summary = ChallengeService.summarize(challenge, now)
            if summary.lifecycle == Lifecycle.DRAFT:
                raise StatsError(StatsErrorReason.UNAVAILABLE)
            if is_owner_view:
                if challenge.owner_id != user_id and role != Role.MANAGER:
                    raise StatsError(StatsErrorReason.UNAVAILABLE)
            else:
                own = await EnrollmentRepository(session).member_for_user(challenge_id, user_id)
                if own is None or (
                    audience == StatsAudience.TEAM and own.status != MembershipStatus.JOINED
                ):
                    raise StatsError(StatsErrorReason.UNAVAILABLE)
                if audience == StatsAudience.PERSONAL:
                    member = own
            goals = tuple(
                Goal(row.id, row.name, row.unit, row.frequency, row.target)
                for row in await challenges.activities(challenge_id)
            )
            observed_at = min(now, challenge.cancelled_at) if challenge.cancelled_at else now
            yield ReportContext(
                repository,
                summary,
                goals,
                challenge.start_date,
                challenge.end_date,
                ZoneInfo(challenge.timezone),
                observed_at,
                member,
                member_name,
            )


def _roster(members: Iterable[Membership]) -> tuple[tuple[int, datetime, datetime | None], ...]:
    return tuple((member.id, member.joined_at, member.ended_at) for member in members)


def _joined(members: Iterable[Membership]) -> tuple[int, ...]:
    return tuple(member.id for member in members if member.status == MembershipStatus.JOINED)


def _personal_line(
    goal: Goal,
    period: Period | None,
    closed: list[Period],
    schedule: list[Period],
    totals: MemberTotals,
    eligible: dict[Period, tuple[int, ...]],
    member: Membership,
    today: date,
    month: CalendarMonth | None,
) -> ActivityStats:
    def amount(item: Period) -> int:
        return totals.get((goal.id, item.start), {}).get(member.id, 0)

    joined = member.status == MembershipStatus.JOINED
    current = PersonalTotal(amount(period), goal.target) if joined and period is not None else None
    completed_periods = [item for item in closed if member.id in eligible[item]]
    completion = Completion(
        sum(amount(item) >= goal.target for item in completed_periods), len(completed_periods)
    )
    remaining = (
        forecast(schedule, today, month, goal.target, current.remaining if current else goal.target)
        if month is not None and joined
        else None
    )
    return ActivityStats(goal, current, completion, remaining)


def _visible_team(
    goal: Goal, eligible: tuple[int, ...], amounts: dict[int, int], minimum: int
) -> TeamTotal | None:
    if len(eligible) < minimum:
        return None
    return team_total(goal.target, (amounts.get(member_id, 0) for member_id in eligible))


def _team_line(
    goal: Goal,
    period: Period | None,
    closed: list[Period],
    schedule: list[Period],
    totals: MemberTotals,
    eligible: dict[Period, tuple[int, ...]],
    joined: tuple[int, ...],
    today: date,
    month: CalendarMonth | None,
    *,
    completed: dict[PeriodKey, int],
    minimum: int,
) -> ActivityStats:
    def amounts(item: Period) -> dict[int, int]:
        return totals.get((goal.id, item.start), {})

    current = _visible_team(goal, joined, amounts(period), minimum) if period is not None else None
    usable = [item for item in closed if len(eligible[item]) >= minimum]
    completion = (
        Completion(
            sum(completed.get((goal.id, item.start), 0) for item in usable),
            sum(len(eligible[item]) for item in usable),
        )
        if usable or minimum == 0 or not closed
        else None
    )
    team_goal = len(joined) * goal.target
    remaining = (
        forecast(schedule, today, month, team_goal, current.remaining if current else team_goal)
        if month is not None and len(joined) >= minimum
        else None
    )
    return ActivityStats(goal, current, completion, remaining)
