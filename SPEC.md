# Telegram Challenge Bot — MVP Specification

Status: Proposed implementation contract. Decisions marked as defaults are intentionally chosen for an MVP, not confirmed product requirements. Implement one increment at a time, stopping for human acceptance after each increment.

## 1. Goal and scope

Build a private-chat Telegram bot where a manager grants challenger privileges, challengers create password-protected habit challenges, and participants join and record quantitative activity with minimal friction. Initial use case: Rajab, Sha'ban and Ramadan. Keep the domain generic; no Islamic dates or activities are hardcoded. All progress is self-reported.

In scope: registration, roles, challenge creation, search and invite links, capacity, private access codes, daily/weekly integer targets, quick logging, custom amounts, undo, personal/team statistics, owner dashboards, reminders, final summaries, deployment, tests and backups.

Out of scope: public/unlisted challenges, Mini Apps, payments, group-chat commands, leaderboards, photos/proof, social feeds, automatic Hijri dates, phases, monthly/custom target frequencies, backdating, translations beyond initial English UI, web dashboard, Redis, microservices. Build user-facing strings in one module or locale files to make future Kazakh/Russian translations straightforward.

## 2. Stack and architectural rules

- Python 3.12; aiogram 3.x long polling; PostgreSQL 16 or a supported newer release; SQLAlchemy 2.x async with asyncpg; Alembic migrations; uv and committed uv.lock; pydantic-settings; argon2-cffi; pytest, pytest-asyncio; Ruff; Docker and Compose.
- Pin a mutually compatible dependency set with uv lock. No unbounded dependency upgrades between increments.
- Single application process and polling replica per token. One async reminder worker in the same process. No inbound public HTTP endpoint needed. Use a managed/persistent PostgreSQL service in production.
- Handlers parse input, authorize via service methods, call business services and render results. Services enforce rules/transactions; repositories handle database access. No business rules solely in keyboards or handlers. Inject clock and Telegram notification transport for tests. One AsyncSession per operation/update or explicit service unit of work; never share a session across concurrent tasks.
- Use aiogram FSM for temporary conversational input; in-memory FSM acceptable for MVP. On restart unfinished custom input is discarded; `/start` and `/cancel` safely reset input. Persist challenge drafts so owners can resume after restarts. Do not add Redis solely for FSM persistence.
- Suggested project layout:

```text
src/challenge_bot/
  __main__.py
  config.py
  bot/
    routers/{common,admin,challenger,participant}.py
    keyboards.py
    callbacks.py
    states.py
    texts.py
  domain/{enums,periods,errors}.py
  services/{users,challenges,memberships,progress,stats,notifications}.py
  db/{models,session,repositories}.py
  workers/reminders.py
alembic/
tests/{unit,integration}/
.env.example
Dockerfile
compose.yaml
pyproject.toml
uv.lock
README.md
```

Environment: BOT_TOKEN, DATABASE_URL (postgresql+asyncpg), MANAGER_TELEGRAM_IDS (comma-separated numeric IDs), DEFAULT_TIMEZONE=Asia/Almaty, LOG_LEVEL=INFO. Set production credentials via platform secrets. Do not commit `.env`. Store all timestamps UTC in TIMESTAMPTZ; local schedule settings use IANA timezone names.

## 3. Roles and authorization

Every private-chat `/start` upserts a user by Telegram ID; username/display name are mutable metadata. A normal participant can also be a challenger and join their own or others' challenges. Managers are bootstrapped from environment IDs, not usernames or bot commands; they inherit challenger permissions. Manager can list registered users, grant/revoke challenger role by Telegram ID, suspend/unsuspend users, view/manage all challenges, take ownership of orphaned challenges (record audit event). No manager grants from the Telegram UI.

Challenger can create/resume drafts, publish and manage their own challenges, rotate access code, increase capacity before start, remove participants, cancel challenges, view participant progress. Only active challengers/managers can perform owner actions. Revoking challenger privilege does not delete or cancel their challenges or revoke participation; manager can take over. Suspension blocks user mutations and reminders until restored; historical data remains. Authorization checked on every handler and service, even stale/forged callback data. Manager cannot suspend self or another environment manager. All activity logs belong to the actor; owners/managers cannot fabricate or edit another user's submissions.

## 4. Lifecycle and access

Challenge fields: name, optional description, unique non-secret short code, owner, inclusive local start/end dates, positive maximum participant count, timezone, access code hash, status marker (DRAFT/PUBLISHED/CANCELLED), timestamps. Effective status derived at query time: DRAFT; CANCELLED; REGISTRATION when published and local today < start; ACTIVE when start <= today <= end; COMPLETED when local today > end. Full is a registration capacity flag, not a separate state. No reliance on a scheduler to enforce lifecycle.

Defaults and validation: name 1–80 chars; description up to 1000; capacity 1–500; duration 1–366 days; activity count 1–10; publishing requires future start date, valid dates, at least one valid activity, and access code. Drafts editable, delete drafts with confirmation (or archive). Published challenge activity definitions, timezone and dates immutable. Before start, capacity may increase and access code may be rotated; after start, access code irrelevant since enrollment is closed. Owner/manager can cancel a published noncompleted challenge with confirmation; keep all records, stop logging/reminders, show cancellation notice. Finished history remains read-only.

Search: case-insensitive name substring or exact challenge code; only published upcoming challenges, show full indicator; no member identities or activity logs before joining. Paginate 10 results. Challenge code unique and non-secret. Invitation link `https://t.me/<bot_username>?start=join_<code>` navigates to challenge details, not automatic join. Use short URL-safe code. All MVP challenges are discoverable but access-restricted. Generate cryptographically random access code (e.g. 12 alphanumeric characters); store only Argon2id hash, show plaintext only on creation/rotation, never in logs or callbacks. Rate limit failed access attempts per user/challenge (e.g. 5 per 15 minutes) and globally per user (e.g. 15 per 15 minutes), persist counters or attempt records; use generic error and expire old records. Do not accept passwords in group chat. Best-effort delete password messages; explain Telegram chats with bots are not end-to-end encrypted.

Joining: show title, rules, target list, capacity, dates and privacy notice before entering password. Explicitly state owner/manager can see individual progress, participants see aggregates only. A valid password is not enough: recheck enrollment window, suspension, active membership, capacity and access code version in transaction. Lock challenge row (`SELECT ... FOR UPDATE`) before checking/inserting membership; enforce unique (challenge_id,user_id). Repeated successful join returns existing membership, never another seat. Capacity counts JOINED memberships. Owner can also join, consuming a seat. Users may withdraw with confirmation; during registration allow voluntary rejoin if capacity/password valid; removed participants cannot self-rejoin in MVP. After start no new/rejoining membership. Owners can remove users with confirmation and optional reason. Preserve history; membership is never hard-deleted.

## 5. Activities and progress semantics

Activity fields: challenge_id, name, description optional, unit label (repetitions/pages/occasions/etc.), frequency DAILY/WEEKLY, minimum_target (positive integer), quick_amounts (1–4 distinct positive integer values), sort_order. Name unique within a challenge (case-insensitive). Defaults: maximum target and single submission 1,000,000, activity name <= 60 chars, description <= 500, unit <= 30. Validate lengths/values before persistence. For binary activities set target 1, preset [1]. No hardcoded activity names. Activities cannot be modified after publishing.

Period calculation: daily = local calendar day. Weekly = Monday–Sunday local time. Clip both at challenge start/end; partial weeks keep full weekly target. Use timezone-aware UTC now, convert to challenge local date, and compute half-open local date interval [start, end_exclusive). No destructive midnight reset. Persist the period start date for each event for convenient grouping; derive it consistently in pure domain logic. No carryover of excess or missing progress. Calendar-month reports are descriptive and do not change daily/weekly targets. Do not interpret calendar months as Hijri months. For a weekly period spanning months, monthly completion reports attribute it to the month in which its clipped period ends; show this rule in help.

Logging: each input is an increment, not an overwrite. Example +33, +33, +34 = 100. Allow exceeding target. Only owner of a JOINED membership in an active challenge can log to an activity in that same challenge. Use server receipt time for period (not user-supplied date). Positive whole numbers only. Each submission creates immutable event with amount, recorded_at UTC, period_start, activity and membership. Use unique Telegram callback query ID (or chat/message ID for text) as source key for replay protection. Repeated deliberate clicks on the same preset are separate submissions, not duplicate deliveries. Use a short per-user rate limit against abuse; answer every callback; show updated total and remaining. No general edit or backdating. For stale screens crossing periods, refuse and render fresh dashboard rather than logging to unexpected period.

Undo: confirmation has an inline Undo button tied to exact event ID; allow owner to undo any still-valid own event in its current period while challenge active and membership JOINED. Soft mark `undone_at`, do not delete; transactional conditional update where undone_at is NULL; repeated undo is harmless. No negative progress. A simple Recent entries screen (last 10 current-period events) allows correction if confirmation lost. Recalculate statistics from non-undone events. Old period changes not allowed; ended challenge read-only. Use event log as source of truth, not mutable aggregate counters.

## 6. Statistics and privacy

Personal: each activity has amount done, target, remaining=max(0,target-done), completion indicator; history per period, challenge dates, total completion ratio. Dashboard prioritizes current daily and weekly goals. Monthly/challenge report shows completed eligible periods / elapsed closed eligible periods separately by activity; display current open periods separately. Avoid dividing by zero; use `—` for no eligible periods. Do not average raw quantities across activities.

Team current-period stats per activity: eligible = currently JOINED members; goal = n*target; raw total = sum member amounts; credited progress = sum(min(member amount,target)); remaining = goal - credited; completed participants = count(amount>=target). For example, targets 100, A=150, B=50 => raw 200, credited 150, remaining 50, completed 1/2. Extra work by A does not hide B's unmet individual goal. An empty team has no completion percentage. No public rankings, names or individual logs for participants. Suppress aggregate numeric breakdown if fewer than 3 eligible members (may reveal personal data); still show own stats. Owner/manager may see authorized individual stats and view paginated member list, activity breakdown, last reported activity and history.

Historical eligible periods: membership joined before start by policy; include periods intersecting membership participation during active challenge. If a member withdraws/is removed, keep closed-period history and event data; include that member in the historical period that contains their exit (if they participated in it), but exclude from future periods and live team metrics. Record participation end timestamp. Document live versus historical cohort differences. A voluntary leave and rejoin before start restores the same membership; since no progress exists pre-start, this is safe.

Month-end planning: for each activity, calculate the remaining scheduled workload through the earlier of calendar month end and challenge end. For daily goals, include today (if active) and future eligible daily periods; for weekly goals, include the current and future clipped weekly periods whose period end falls in that month. Sum current-period remaining (capped per member) plus full targets for future periods, assuming the current roster remains unchanged. For personal planning use only that participant; team planning uses current JOINED roster and privacy threshold. Show this as a forecast, separate from missed closed periods, which cannot be recovered or carried over. A weekly period ending in the next month is shown in the weekly dashboard but not in this month forecast. Recompute on demand; do not persist forecasts. Later custom challenge phases can provide Rajab/Sha'ban/Ramadan-specific month boundaries.

At end: final personal and owner reports; aggregate participant report respects privacy threshold. No leaderboard in MVP. Reminders use supportive neutral language, no guilt, shame or spiritual rankings. Owner/manager individual tracking disclosed before join. `/privacy` and `/help` explain self-reporting, storage, visibility, notification settings and deletion request contact. Minimize stored personal data; don't collect phone numbers, prayer details beyond selected activity totals, or log passwords/individual activity amounts in operational logs. Plan user deletion/retention policy before public launch; propose 180-day post-challenge retention with anonymization/deletion workflow reviewed by manager before automation. This is a policy proposal, not a claim of legal compliance.

## 7. Telegram UI contract

Private chat only. `/start` upserts user and routes deep links; `/menu` dashboard; `/help`; `/cancel` exits current FSM without deleting saved draft; `/privacy`. Use reply keyboard for persistent main menu or inline main menu; inline keyboards for contextual actions. Answer callback query promptly, including stale/invalid callbacks. Keep callback_data <=64 UTF-8 bytes: compact identifiers (numeric IDs, action prefix), never credentials or user text. Validate all referenced resources and owner/membership from DB. Escape untrusted HTML/Markdown in messages or use plain text. Paginate long lists; handle message edit not modified/deleted errors safely.

Participant main menu: My challenges | Find challenge | Settings | Help. Challenger extra: Manage challenges | Create challenge. Manager extra: Users & roles | All challenges. Multiple memberships: My challenges shows active/upcoming/completed tabs. Selecting active challenge opens activity dashboard. For a single active membership provide direct dashboard shortcut. No need to choose challenge again for each input.

Example dashboard (tap activity, tap quantity):

```text
Three Months Challenge
Daily: Salawat 66/100; Istighfar 0/100
Weekly: Tahajjud 0/1
[Salawat 66/100] [Istighfar 0/100]
[Tahajjud 0/1] [Team progress]
[Recent entries] [Back]

Salawat — 66/100, 34 remaining
[+33] [+100] [+34 remaining]
[Custom amount] [Back]

Saved +33. Salawat: 99/100 (1 remaining)
[Undo] [Add more] [Activities]
```

Two taps from active challenge dashboard (not from arbitrary menus). When remaining is positive, optionally include a unique +remaining button in addition to configured presets. Do not prompt confirmation for every log; immediate undo is the correction mechanism. Custom amount starts FSM, accepts positive integer only, shows result; cancel/back clears state. On dashboard refresh preserve ability to undo a specific prior event via confirmation or Recent entries. Avoid generating a new message per tap unnecessarily; edit dashboard when safe, ensure undo remains reachable.

Challenge creation wizard: name -> description/skip -> start -> end -> timezone (default shown, valid IANA) -> capacity -> create activities one by one (name, description/skip, unit, daily/weekly, target, quick amounts) -> preview -> save draft or publish -> show code/password/invite. Input dates as YYYY-MM-DD. Confirm publish; allow review/edit or remove draft activities. Save draft after each completed field where practical; recover from restart at review/edit screen. Cancellation/withdrawal/removal/privilege changes ask for confirmation; refresh authorization before execution.

## 8. Reminders and notifications

Defaults (challenge-local timezone): daily progress reminders at 12:00 and 20:00; weekly Sunday 20:00 progress reminder; optional calendar-month summary at first day of next month 09:00; challenge start and completion summary. If challenge ends on a different weekday, final report includes clipped weekly period. Upcoming reminder day before start at 18:00 is optional (implement after core reminder tests). Send each daily reminder only if at least one daily goal remains when it is sent. Send the weekly reminder only if at least one weekly goal remains. Include personal amount/remaining for each relevant activity and privacy-safe team credited progress; include button to open challenge dashboard. Completion celebration can be shown inline immediately; avoid extra notification spam.

Settings: global reminders enabled, per-membership mute, per-user global daily/weekly toggle (MVP may keep one global toggle plus per-membership mute), final summaries respect global mute; distinguish essential cancellation notices from motivational reminders in settings. Default reminders on after explicit disclosure at join. No sending to someone who never started bot, suspended user, withdrawn/removed membership or a muted membership. Consolidate multiple activities in one notification per challenge per cadence; if daily and weekly reminders coincide, combining is optional later. Do not hardcode prayer times or assume a user's prayer schedule.

Persist scheduling, not in-memory timers alone: worker periodically discovers due notifications (e.g. every 60 sec), creates durable outbox rows with unique key `(membership_id, kind, period_key)`, then claims/sends pending rows. Claim safely and recover expired claims. Recheck eligibility before send. Generate message from current database progress at send time. Short grace window (e.g. 2 hours for routine reminders) avoids flooding after downtime; start/end notices may have up to 24h grace. Store due_at, attempts, next_attempt_at, status, sent_at and sanitized error. Retry Telegram RetryAfter respecting retry_after; exponential backoff for transient failures; cap retries; mark blocked users unreachable on Forbidden, resume after /start. Limit send concurrency and rate; no broadcast in tight loop. Exactly-once delivery is not achievable across database and Telegram API; rare duplicate after successful send followed by crash is possible, document this. Deduplicate scheduled jobs and normal retries; avoid claiming exact-once guarantees. No weekly notification for completed/cancelled challenge after end. Monthly summary may still deliver the final partial month via final report; avoid overlapping redundant notifications.

## 9. Database contract

Use migrations, foreign keys, check constraints, unique constraints and indexes. Suggested normalized schema; small implementation changes allowed if invariants preserved.

| Table | Key columns / constraints |
| --- | --- |
| users | id BIGINT PK; telegram_id BIGINT UNIQUE; username nullable; display_name; is_challenger; suspended_at; reminders_enabled; unreachable_at; created_at, updated_at |
| challenges | id PK; owner_id FK users; code UNIQUE; name; description; start_date DATE; end_date DATE; timezone; capacity CHECK >0; status marker; password_hash nullable for incomplete draft; password_version; published_at; cancelled_at; timestamps |
| activities | id PK; challenge_id FK; name; description; unit; frequency; target CHECK >0; quick_amounts integer array or JSONB; sort_order; unique normalized name within challenge |
| memberships | id PK; challenge_id FK; user_id FK; status JOINED/WITHDRAWN/REMOVED; joined_at; ended_at nullable; muted; UNIQUE(challenge_id,user_id) |
| progress_entries | id PK; membership_id FK; activity_id FK; amount CHECK >0; period_start DATE; recorded_at; undone_at nullable; source_key UNIQUE; enforce activity challenge matches membership challenge in service (composite FKs optional) |
| access_attempts | id PK; user_id FK; challenge_id FK; attempted_at; result flag; indexed user/time and user/challenge/time |
| notification_outbox | id PK; membership_id FK; kind; period_key; due_at; status; attempts; next_attempt_at; claim_until; sent_at; sanitized_error; UNIQUE(membership_id,kind,period_key) |
| audit_events | id PK; actor_user_id FK; action; target_type; target_id; metadata JSONB (no secret or progress); created_at |

Index challenges(status,start_date), memberships(challenge_id,status), memberships(user_id,status), progress_entries(membership_id,activity_id,period_start) (partial on undone_at IS NULL if useful), outbox(status,next_attempt_at), audit_events(target_type,target_id). Avoid stored aggregate progress tables until performance measured. Use SQL SUM and grouped queries, not N+1 queries per participant. Prevent accidental cascading destruction of history. Model enums with explicit values. Use challenge row locking for membership changes and other mutually conflicting state transitions; progress/undo recheck challenge and membership under appropriate transaction locks (consistent lock order challenge -> membership -> entry). Store database IDs in callbacks compactly. Persist access-attempt rate limit and verify password version when joining. Avoid holding DB locks while sending Telegram messages.

## 10. Incremental implementation plan and acceptance gates

### Increment 0 — Foundation
Deliver repo skeleton, dependencies, config, Docker Compose for PostgreSQL, initial migrations (only tables needed now), bot entry point, README and `.env.example`. Add lint and test commands. Implement `/start`, `/help`, `/cancel`, logging, private chat guard and graceful shutdown. Test config and DB connection. Manual: create test token via BotFather; run local DB + bot; send `/start`; restart; verify same user row. Gate: migrations on clean DB, lint/test pass, no credentials committed.

### Increment 1 — Roles
Implement users, participant/challenger/manager menus, manager grants/revokes and suspend/unsuspend, audit events. Ensure username changes don't create new account. Tests: nonmanager can't grant; forged callback denied; suspension, revocation, self-manager protection; managers from env. Manual: use three accounts, grant/revoke a challenger, inspect menus and authorization. Gate: privileges enforced in services not just menus.

### Increment 2 — Challenges and activities
Implement models, draft wizard, edit/resume, preview/publish, random access code, code/invite, owner list, cancellation, effective lifecycle and period domain functions. Tests: invalid date/capacity/targets, duplicate names, draft restart, ownership, immutable published configuration, timezone boundaries and partial weeks. Manual: create challenge with daily 100 and weekly 1; restart during draft; publish; test invalid inputs. Gate: published challenge visible only where appropriate; no membership yet required.

### Increment 3 — Discovery and enrollment
Implement search, pagination, invite deep links, privacy acknowledgement, password hashing/rate limit, registration, withdrawal and owner removal. Tests: wrong/correct code, rotation, stale callback, duplicate join, capacity race (two concurrent joins to final seat; exactly one succeeds), full/started/cancelled, unauthorized removal, no raw password persisted. Manual: join from second/third account; fill capacity; restart and verify membership. Gate: real PostgreSQL concurrency tests pass.

### Increment 4 — Progress and undo
Implement active dashboard, presets, custom input, source-key idempotency, event store, recent entries, undo. Use injected fake clock to simulate active dates and boundaries; do not expose production time-travel commands. Tests: +33/+33/+34=100; overtarget; valid/invalid custom; duplicated source key; two distinct clicks; undo twice; another user cannot undo; wrong activity/challenge, inactive/withdrawn, stale previous-day callbacks, local midnight and Sunday/Monday. Manual: test two-tap flow on phone with active challenge from a test-only seed fixture; restart and verify totals. Gate: exact totals after concurrent inputs and undo.

### Increment 5 — Statistics and owner dashboard
Implement personal and team current/period/history reports, capped credited totals, eligible roster, privacy threshold, owner participant pages and per-activity progress. Tests: 150+50 for two 100 targets, missing events count zero, undone ignored, multiple frequencies not mixed, empty cohort, partial weeks, month-end forecast including future periods and challenge end clipping, withdrawn/removal history, unauthorized access. Manual: three participants record different progress; compare dashboard to database; check participant versus owner privacy. Gate: all numbers independently reproducible from events.

### Increment 6 — Notifications
Implement settings, durable outbox, periodic worker, daily/weekly reminders, start and final notices, monthly summary, retries and shutdown. Fake clock + fake transport for tests. Tests: run worker twice same period, restart pending jobs, mute/blocked/suspended/removed, no notification after cancellation, all goals completed, transient/permanent error and rate limit, stale grace window, privacy-safe content. Manual: test-only short interval or seed due jobs; receive reminders on real devices; restart bot and verify expected behavior. Gate: no ordinary duplicate schedules and no infinite retries; document crash-window duplicate caveat.

### Increment 7 — Production readiness and deployment
Review all permissions, transactional races, validation, callback size, logs, secrets, privacy, dependency locks, backups, monitoring and error handling. Add CI for lint/unit/integration tests (real PostgreSQL). Deploy one bot worker and persistent PostgreSQL on Railway or another always-on host. Run migrations before new version starts (avoid overlapping polling instances); no sleep/scale-to-zero; test graceful termination and DB restore. Configure platform restarts and logs; add heartbeat/worker lag monitoring; test DB backup + restore in separate environment. Test end-to-end from three accounts with a small real pilot before wider rollout. Gate: bot survives restart, DB persists, reminders arrive, restore verified; owner has operational README and rollback procedure.

## 11. Commands and testing policy

README should document exact working commands, e.g. `uv sync`, `docker compose up -d db`, `uv run alembic upgrade head`, `uv run python -m challenge_bot`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`. Configure package layout so module launch works. Provide local `.env.example` and separate production instructions. Use separate dev/prod tokens and databases; never run tests against prod. Use real PostgreSQL for repository and locking integration tests, fake Telegram transport and injected clock for deterministic unit tests. No live Telegram calls in automated CI. Keep prior tests passing; never weaken tests to conceal failures. Use test-only fixture or seed script with controlled dates to manually test active/ended challenges. All DB times in production use real clock. Record migration rollback/restore strategy; prefer forward-compatible changes.

## 12. Codex implementation protocol

Use this file as `SPEC.md` in repository root. Do not build all increments in one run. At the beginning of every task read SPEC.md and current code; implement only requested increment. If requirements conflict or a security-critical choice is unclear, explain before deviating. Choose smallest clean design that meets acceptance criteria. No speculative APIs/features. After implementation run relevant checks; report actual command outputs/test counts, skipped tests, known issues, migrations, exact manual testing steps, files changed and any decisions/deviations. Do not claim tests were run if tools/environment prevented execution. Stop after each increment; wait for developer acceptance before implementing next.

Suggested prompt:

> Read SPEC.md. Implement Increment 0 only. Follow the architecture, security, and testing requirements. Create the files and migrations needed for this increment, not later features. Run available lint/tests and report actual results. Give exact local setup and manual acceptance steps. State anything untested or any deviation. Do not proceed to Increment 1 until I approve.

For subsequent increments replace 0 with the desired number and tell Codex to preserve all prior working functionality. Commit after each accepted increment; keep each increment on a small reviewable branch or commit series.

## 13. References and operational assumptions

- aiogram: https://docs.aiogram.dev/en/latest/ (routers, FSM, polling)
- Telegram Bot API: https://core.telegram.org/bots/api (inline callback payloads, answerCallbackQuery, send limits/errors)
- Railway pricing: https://railway.com/pricing (usage and plan terms change; verify before deployment)

Assumed initial deployment is small (tens to hundreds of members per challenge), trusted community, one process, English UI, one timezone per challenge, private chats, no external verification of worship. The developer should confirm privacy/retention, timezone/calendar rules, access-code policy, owner visibility, reminder times and hosting budget before public launch. These are defaults, not fixed business facts.
