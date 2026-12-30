from datetime import timedelta
from zoneinfo import ZoneInfo

from challenge_bot.bot.challenge_texts import one_line
from challenge_bot.bot.enrollment_texts import STATUS_LABELS
from challenge_bot.domain.challenges import Lifecycle
from challenge_bot.domain.stats import (
    ActivityStats,
    Completion,
    History,
    PersonalTotal,
    Report,
    ReportScope,
    StatsAudience,
    StatsErrorReason,
    TeamTotal,
)

PERSONAL = "My progress"
TEAM = "Team progress"
OWNER = "Owner statistics"
MEMBER = "Participant progress"
HISTORY = "Period history"
BACK_TO_REPORT = "Back to report"
NO_PERIODS = "There are no eligible periods on this page."
HIDDEN = "Team figures are hidden for periods with fewer than three eligible participants."
PRIVATE_HISTORY = "Hidden"
NO_LAST_ACTIVITY = "No progress recorded yet."

SCOPE_LABELS = {
    ReportScope.CURRENT: "Current",
    ReportScope.MONTH: "Monthly",
    ReportScope.CHALLENGE: "Challenge",
}
AUDIENCE_LABELS = {
    StatsAudience.PERSONAL: PERSONAL,
    StatsAudience.TEAM: TEAM,
    StatsAudience.OWNER: OWNER,
    StatsAudience.MEMBER: MEMBER,
}
ERRORS = {
    StatsErrorReason.UNAVAILABLE: "This report is unavailable.",
    StatsErrorReason.MONTH: "That month is outside the available challenge report.",
}


def _ratio(completion: Completion | None) -> str:
    if completion is None or not completion.eligible:
        return "—"
    rate = completion.completed / completion.eligible
    return f"{completion.completed}/{completion.eligible} ({rate:.0%})"


def _personal(total: PersonalTotal) -> str:
    done = " · Complete" if total.remaining == 0 else ""
    return f"{total.amount}/{total.target} · {total.remaining} remaining{done}"


def _team(total: TeamTotal) -> str:
    if not total.eligible:
        return "No eligible participants · —"
    completion = _ratio(Completion(total.completed, total.eligible))
    return (
        f"Raw {total.raw} · Credited {total.credited}/{total.goal}\n"
        f"Remaining {total.remaining} · Completed {completion}"
    )


def _activity(line: ActivityStats, report: Report, audience: StatsAudience) -> str:
    goal = line.goal
    items = [f"{one_line(goal.name)} · {goal.frequency.value.title()} · {one_line(goal.unit)}"]
    if isinstance(line.challenge_total, PersonalTotal):
        items.append(f"Challenge progress · {_personal(line.challenge_total)}")
    elif isinstance(line.challenge_total, TeamTotal):
        items.append(f"Challenge progress\n{_team(line.challenge_total)}")
    elif audience == StatsAudience.TEAM:
        items.append(f"Challenge progress · {PRIVATE_HISTORY}")
    if isinstance(line.current, PersonalTotal):
        items.append(f"Current period · {_personal(line.current)}")
    elif isinstance(line.current, TeamTotal):
        items.append(f"Current period\n{_team(line.current)}")
    elif report.challenge.lifecycle == Lifecycle.ACTIVE and audience == StatsAudience.TEAM:
        items.append(f"Current period · {PRIVATE_HISTORY}")
    if report.scope != ReportScope.CURRENT:
        value = (
            PRIVATE_HISTORY
            if line.completion is None and audience == StatsAudience.TEAM
            else _ratio(line.completion)
        )
        items.append(f"Closed-period completion · {value}")
    if line.forecast is not None:
        items.append(f"Month-end forecast · {line.forecast} remaining")
    return "\n".join(items)


def report(data: Report, audience: StatsAudience) -> str:
    challenge = data.challenge
    title = AUDIENCE_LABELS[audience]
    if challenge.lifecycle == Lifecycle.COMPLETED and data.scope == ReportScope.CHALLENGE:
        title = f"Final report · {title}"
    if data.month:
        title += f" · {data.month.month.first:%B %Y}"
    label = f"{challenge.start_date} through {challenge.end_date} · {challenge.timezone}"
    sections = [f"{one_line(challenge.name)}\n{title}\n{label}"]
    if data.member_name:
        sections.append(one_line(data.member_name))
    if data.member_status:
        sections.append(STATUS_LABELS[data.member_status])
    if data.last_activity:
        last = data.last_activity
        local = last.recorded_at.astimezone(ZoneInfo(challenge.timezone))
        sections.append(f"Last reported · {one_line(last.name)} · {local:%Y-%m-%d %H:%M}")
    elif audience == StatsAudience.MEMBER:
        sections.append(NO_LAST_ACTIVITY)
    if audience == StatsAudience.TEAM:
        sections.append(HIDDEN)
    if data.forecast_month and any(line.forecast is not None for line in data.activities):
        sections.append(f"Month-end forecast · {data.forecast_month.first:%B %Y}")
    sections.extend(_activity(line, data, audience) for line in data.activities)
    return "\n\n".join(sections)


def history(data: History, audience: StatsAudience) -> str:
    goal = data.goal
    sections = [
        f"{one_line(data.challenge.name)}\n{HISTORY} · {one_line(goal.name)}"
        f" · {goal.frequency.value.title()}"
    ]
    if data.member_name:
        sections.append(one_line(data.member_name))
    if audience == StatsAudience.TEAM:
        sections.append(HIDDEN)
    if not data.rows:
        sections.append(NO_PERIODS)
    for row in data.rows:
        start, end = row.period.start, row.period.end_exclusive - timedelta(days=1)
        period = str(start) if start == end else f"{start} through {end}"
        if isinstance(row.total, PersonalTotal):
            amount = _personal(row.total)
        elif isinstance(row.total, TeamTotal):
            amount = _team(row.total)
        else:
            amount = PRIVATE_HISTORY
        sections.append(f"{period} · {row.status.value}\n{amount}")
    return "\n\n".join(sections)
