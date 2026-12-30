# Telegram Challenge Bot

The bot lets challengers publish private challenges with daily or weekly activities. Participants can join with an access code, log progress, and review personal and team reports. The implementation plan is in [SPEC.md](SPEC.md).

## Run locally on Windows

1. Install uv and Docker Desktop. Start Docker Desktop and wait for the Linux engine to be ready. [uv installation](https://docs.astral.sh/uv/getting-started/installation/) · [Docker Desktop installation](https://docs.docker.com/desktop/setup/install/windows-install/)
2. In Telegram, open @BotFather, send `/newbot`, and follow the prompts for a test bot. Save the token locally. [@BotFather](https://t.me/BotFather) · [Telegram bot setup](https://core.telegram.org/bots/features#botfather)
3. From the repository root in PowerShell, create the local configuration. The commands use the same generated password for PostgreSQL and the application's database URL.

   ```powershell
   if (-not (Test-Path .env)) {
       $dbPassword = (New-Guid).ToString('N')
       $dbUrl = "postgresql+asyncpg://challenge_bot:$($dbPassword)@127.0.0.1:55432/challenge_bot"
       $envLines = (Get-Content .env.example) -replace '^POSTGRES_PASSWORD=$', "POSTGRES_PASSWORD=$dbPassword"
       $envLines -replace '^DATABASE_URL=$', "DATABASE_URL=$dbUrl" |
           Set-Content -LiteralPath .env -Encoding ascii
   }
   notepad .env
   ```

   Set `BOT_TOKEN` to your test token. If `.env` already exists, verify that the password in `DATABASE_URL` matches `POSTGRES_PASSWORD`. Keep `.env` local and use a separate token for production.
4. Install the locked dependencies, start PostgreSQL, apply migrations, and run the bot.

   ```powershell
   uv python install 3.12
   uv sync --locked
   docker compose up -d --wait db
   uv run --locked alembic upgrade head
   uv run --locked alembic current
   uv run --locked python -m challenge_bot
   ```

   Expect `0007_noon_reminder (head)` from Alembic, then `Connected to PostgreSQL` and aiogram polling logs from the bot. Use Ctrl+C to stop the bot. Use `docker compose stop db` to stop PostgreSQL and retain the data volume. If port 55432 is already in use, set a free `POSTGRES_PORT` and use it in `DATABASE_URL`.

## Configure managers

Send `/start` or `/menu` in a private chat with the bot to find your numeric Telegram ID. Put one or more IDs in `MANAGER_TELEGRAM_IDS` in `.env`, separated by commas, then restart the bot. Managers gain challenger permissions and access to **Users & roles**. An empty setting allows ordinary registration with no manager access.

Suspension blocks access even when an account is later added to the manager list. An active manager can restore a previously suspended account. Managers can manage challenges from **All challenges**.

## Automated checks

Run from the repository root.

```powershell
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

With `TEST_DATABASE_URL` unset, pytest skips the PostgreSQL tests. To run the full suite against the local Compose database, create a separate empty database once.

```powershell
docker compose exec -T db createdb -U challenge_bot challenge_bot_test
```

Then run the tests with its connection URL. The integration suite applies migrations to this database. Use a disposable database for these tests.

```powershell
$appDatabaseUrl = (Get-Content .env | Where-Object { $_ -like 'DATABASE_URL=*' }) -replace '^DATABASE_URL=', ''
$env:TEST_DATABASE_URL = $appDatabaseUrl -replace '/challenge_bot$', '/challenge_bot_test'
try { uv run --locked pytest } finally { Remove-Item Env:TEST_DATABASE_URL }
```

The automated tests use simulated Telegram updates. PostgreSQL coverage includes enrollment races, progress replay protection, concurrent undo, authoritative event totals, report permissions, team privacy, historical cohorts, and notification scheduling, claim recovery, eligibility, and retries.

If pytest reports a Windows permissions error for its temporary directory, choose a fresh one explicitly.

```powershell
$pytestTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("challenge-bot-pytest-" + (New-Guid).ToString('N'))
uv run --locked pytest --basetemp $pytestTemp
```

## Notifications

The goal is the total for the whole challenge. For example, a daily minimum of 10 for seven days gives a challenge goal of 70. After recording 12, your challenge progress stays at `12/70` the next day. Dashboards and reminders use this running total.

Participants can turn reminders on or off in **Settings**, or mute all notices from an individual challenge in **Challenge details → Notifications**. Reminders are on by default. An essential cancellation notice can still arrive with global reminders off if the challenge is unmuted. If a participant blocks the bot, delivery resumes after unblocking it and sending `/start`.

The bot uses each challenge's local time. Daily reminders are due at 12:00 and 20:00, and weekly reminders on Sunday at 20:00, while the challenge is active. The bot checks progress at each reminder time and skips the reminder if all goals for that cadence are complete. It shows only credited team totals when at least three participants are joined. The start notice is due at midnight on the start date. The previous month's summary is due at 09:00 on the first while the challenge is still active. The final summary is due at 09:00 on the day after the inclusive end date and includes any shortened final week.

The worker starts with the bot and checks for due notices each minute. Daily, weekly, and monthly notifications expire after two hours. Start, final, and cancellation notices expire after 24 hours. The database stores jobs and retry times across restarts. Normal scheduling deduplicates jobs and caps delivery at five attempts. A crash after Telegram accepts a message and before the database records it as sent can still produce a duplicate. A lost response after Telegram accepts the message can have the same effect.

### Manual acceptance for notifications in Git Bash

1. Stop any bot using the same test token. In Git Bash at the repository root, start PostgreSQL, create a separate local database, and start the bot against it. Run `createdb` once.

   ```bash
   docker compose up -d --wait db
   docker compose exec -T db createdb -U challenge_bot challenge_bot_notifications_manual

   TEST_DATABASE_URL="$(uv run --locked python -c 'from dotenv import dotenv_values; from sqlalchemy.engine import make_url; print(make_url(dotenv_values(".env")["DATABASE_URL"]).set(database="challenge_bot_notifications_manual").render_as_string(hide_password=False))')" &&
     test -n "$TEST_DATABASE_URL" &&
     export TEST_DATABASE_URL DATABASE_URL="$TEST_DATABASE_URL" &&
     uv run --locked alembic upgrade head &&
     uv run --locked python -m challenge_bot
   ```

2. Send `/start` to the test bot in Telegram and copy your numeric ID. This registers you in the test database. Press **Ctrl+C** in the same Git Bash window where the bot is printing its logs. Run the `read` line on its own and enter the ID when prompted. Then run the remaining lines to seed and start the bot again. The timezone puts the test challenge in its 12:00 hour.

   ```bash
   read -r -p 'Telegram ID from /start: ' telegram_id
   timezone="$(uv run --locked python -c 'from datetime import UTC, datetime; h = (12 - datetime.now(UTC).hour + 12) % 24 - 12; print(f"Etc/GMT{-h:+d}" if h else "Etc/GMT")')"
   uv run --locked python tests/manual/seed_progress.py --telegram-id "$telegram_id" --timezone "$timezone" --name "Notification acceptance" &&
     MANAGER_TELEGRAM_IDS="$telegram_id" uv run --locked python -m challenge_bot
   ```

3. Expect a private **Noon progress reminder** showing **Read** at `0/100 pages` and `100 remaining`, without a team total. Tap **Open activity dashboard**. A separate start notice is expected.
4. Press **Ctrl+C** and restart with `MANAGER_TELEGRAM_IDS="$telegram_id" uv run --locked python -m challenge_bot` in the same terminal. Wait for a worker cycle, around one minute. The same reminders should not arrive again. Send `/menu` and select **Settings → Turn reminders off**. Open **My challenges → Challenge details → Notifications** for **Notification acceptance** and select **Mute challenge**.
5. Press **Ctrl+C** again and repeat the seed and restart command from step 2 with the name `"Notification opt-out"`. Leave this second challenge unmuted. Wait for a worker cycle. Expect no start or progress reminders for the new challenge. In **Manage challenges**, open and cancel each of the two challenges. Within a worker cycle, expect a cancellation notice for **Notification opt-out** only. Open **Settings** and verify global reminders are still off.
6. Press **Ctrl+C** and run `unset DATABASE_URL TEST_DATABASE_URL` in the same terminal before restarting your usual bot.

## Manual acceptance for statistics in Git Bash

Use a disposable database and three Telegram accounts. Stop any bot currently using the test token. Run the database creation command once from the repository root.

```bash
docker compose up -d --wait db
docker compose exec -T db createdb -U challenge_bot challenge_bot_statistics_manual

TEST_DATABASE_URL="$(uv run --locked python -c 'from dotenv import dotenv_values; from sqlalchemy.engine import make_url; print(make_url(dotenv_values(".env")["DATABASE_URL"]).set(database="challenge_bot_statistics_manual").render_as_string(hide_password=False))')" &&
  test -n "$TEST_DATABASE_URL" &&
  export TEST_DATABASE_URL DATABASE_URL="$TEST_DATABASE_URL" &&
  uv run --locked alembic upgrade head &&
  uv run --locked python -m challenge_bot
```

Send `/start` from all three accounts while the bot is connected to `challenge_bot_statistics_manual`. Each account needs a registration in that database. Then stop the bot with Ctrl+C and run these commands in the same Git Bash terminal. Type the numeric ID after each prompt. The first account becomes the owner of the seeded challenge and has manager access for this bot run.

```bash
read -r -p 'First Telegram ID ' first
read -r -p 'Second Telegram ID ' second
read -r -p 'Third Telegram ID ' third
uv run --locked python tests/manual/seed_progress.py --telegram-id "$first" --telegram-id "$second" --telegram-id "$third" &&
  MANAGER_TELEGRAM_IDS="$first" uv run --locked python -m challenge_bot
```

1. From **My challenges**, open **Statistics acceptance**. On the **Read** activity, submit `150` from the first account and `50` from the second. From the third, log `100` and undo it.
2. Open **Team progress**. Confirm raw progress is `200`, credited progress is `150/300`, remaining is `150`, and one of three participants completed the target. Check that the weekly activity is shown separately and team pages display no names or individual totals.
3. Open **My progress → Monthly** and the activity's **Period history**. Compare the current period with the closed-period report. The forecast uses the current roster, includes only periods ending this calendar month, and counts the full weekly target even in a partial week.
4. From the first account, open **Manage challenges → Statistics acceptance → Participants**. Open the second account's **Participant progress**. Verify the daily amount and last reported activity, then check its period history. Open **Owner statistics** and compare its team totals to step 2.
5. Withdraw the third account through **Challenge details → Withdraw**. From the first or second account, verify **Team progress** is now hidden and **My progress** is still visible. Verify **Owner statistics** shows the new roster of two, credited progress `150/200`, and `50` remaining. The previous membership stays in the owner roster with its history.
6. If you want to compare with the event log on the freshly seeded challenge, group the non-undone entries by membership and activity. A missing row represents zero for that member and activity.

   ```bash
   docker compose exec -T db psql -U challenge_bot -d challenge_bot_statistics_manual -c 'SELECT a.name, m.id AS membership, SUM(p.amount) AS amount FROM progress_entries p JOIN activities a ON a.id = p.activity_id JOIN memberships m ON m.id = p.membership_id JOIN challenges c ON c.id = a.challenge_id WHERE c.name = $$Statistics acceptance$$ AND p.undone_at IS NULL GROUP BY a.name, m.id ORDER BY a.name, m.id'
   ```

Stop the test bot and run `unset DATABASE_URL TEST_DATABASE_URL` to return to your usual database.

Team challenge totals and the month-end forecast use the currently joined roster. Period reports count progress in each period and use the minimum in the cadence label, such as `10 pages`. When the label is just a unit, period reports use the challenge goal divided across the scheduled periods, rounded up. The forecast is capped by progress still needed to reach the challenge goal. Historical reports use the members who participated in each period, including the exit period when they participated in it. A participant's team summary omits historical periods with fewer than three eligible participants. Owners and managers can inspect authorized individual histories. The monthly report assigns a weekly period to the month of its last included day. A cancelled challenge preserves its history through cancellation. An interrupted period can appear in history but is excluded from closed-period completion.

## Progress regression acceptance

Use a separate local database for the walkthrough. Stop any bot that uses the same test token before starting this one. Run the database creation command once, from PowerShell at the repository root.

```powershell
docker compose up -d --wait db
docker compose exec -T db createdb -U challenge_bot challenge_bot_progress_manual
$appDatabaseUrl = (Get-Content .env | Where-Object { $_ -like 'DATABASE_URL=*' }) -replace '^DATABASE_URL=', ''
$env:TEST_DATABASE_URL = $appDatabaseUrl -replace '/challenge_bot$', '/challenge_bot_progress_manual'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked python -m challenge_bot
```

1. Send `/start` from your test Telegram account. Copy the numeric Telegram ID shown in the menu, then stop the bot with Ctrl+C.
2. In the same PowerShell window, enter that ID when prompted. The test script uses the configured database to seed an active challenge with a daily target of 100 pages and a weekly target of one journal entry.

   ```powershell
   $telegramId = Read-Host 'Telegram ID from /start'
   uv run --locked python tests/manual/seed_progress.py --telegram-id $telegramId
   uv run --locked python -m challenge_bot
   ```

3. Open **My challenges**. With one active membership, it goes directly to the dashboard. Tap **Read**, then **+33**. Tap **Add more**, then **+33** again. Use **Add more → +34 remaining** and verify `100/100` with zero remaining.
4. Tap **Add more → Custom amount**. Send `1.5` and confirm it is rejected. Send `7` and verify `107/100`. Tap **Undo** and verify `100/100` returns.
5. Open **Activities → Recent entries**. Undo one of the `+33` entries and verify the total drops to `67/100`. Return to **Recent entries** and verify the undone entry no longer appears.
6. Log the weekly activity once. Stop and restart the bot, then verify the daily and weekly totals are still present. To check a period rollover on a live bot, keep an old daily amount screen open across midnight in the challenge timezone. Press its amount button and verify the dashboard refreshes without adding an entry. Automated tests exercise local midnight and the Sunday-to-Monday boundary.

After the walkthrough, stop the bot and remove the temporary environment overrides in the same terminal.

```powershell
Remove-Item Env:DATABASE_URL, Env:TEST_DATABASE_URL
```

### Progress setup in Git Bash

Create the database once using the two Docker commands above. Set the connection variables and start the bot from the same Git Bash terminal.

```bash
TEST_DATABASE_URL="$(uv run --locked python -c 'from dotenv import dotenv_values; from sqlalchemy.engine import make_url; print(make_url(dotenv_values(".env")["DATABASE_URL"]).set(database="challenge_bot_progress_manual").render_as_string(hide_password=False))')" &&
  test -n "$TEST_DATABASE_URL" &&
  export TEST_DATABASE_URL DATABASE_URL="$TEST_DATABASE_URL" &&
  uv run --locked alembic upgrade head &&
  uv run --locked python -m challenge_bot
```

Send `/start` in Telegram, stop the bot with Ctrl+C, and then run these commands in the same terminal to seed the challenge and restart.

```bash
read -r -p 'Telegram ID from /start ' telegram_id
uv run --locked python tests/manual/seed_progress.py --telegram-id "$telegram_id" &&
  uv run --locked python -m challenge_bot
```

After the walkthrough, stop the bot and run `unset DATABASE_URL TEST_DATABASE_URL` to return to the usual database settings.

The bot limits new submissions to ten per account in five seconds. Individual activity totals come from entries that have not been undone.

## Enrollment regression acceptance

1. Follow the setup commands above on the current migration head. As an active challenger or manager, publish a challenge starting at least two days ahead with capacity `2`. Save the invite link and private access code locally.
2. On a second Telegram account, open the invite link in the bot's private chat. Check the challenge details, dates, activity targets, and the notice explaining who can see individual progress. Confirm that the account still has no membership under **My challenges**.
3. Open the invite again, tap **Review privacy & join**, then **I understand**. Try one wrong code and check the generic error. Enter the correct code and check the joined confirmation. If Telegram permits deletion, the code message should disappear.
4. From a third account, open **Find challenge** and search for part of the name in different casing or enter the public challenge code. Join to fill the second seat. Check that the owner sees **Full** in search results and both accounts under **Manage challenges → Participants**. Restart the bot and confirm both accounts still see the challenge under **My challenges → Upcoming**.
5. On the second account, tap **Withdraw** and confirm. Check that a seat opens, then rejoin with the code before the start date. From the owner account, open **Participants** and remove the second account with an optional reason. Verify the third account is still joined, and the second account sees **Removed** on its membership and cannot rejoin.
6. On the third account, withdraw. Rotate the access code as the owner. Check that the invite link stays the same, the old code is rejected, and the new code works from a fresh join prompt.

The code prompt applies a limit of five unsuccessful or in-flight attempts per challenge and 15 per account across challenges within 15 minutes. The bot uses the same response for a rejected code and for rate limiting. Expired records stop counting automatically and are pruned during later eligible attempts. Users can run `/privacy` in a private chat to review data and visibility.

## Challenges regression acceptance

1. Start the bot on the current migration head. Use an active challenger or manager account and open **Create challenge** in a private chat.
2. Enter a name and skip the description. Send an invalid start date such as `2030-02-30`, then choose a valid start date at least two days ahead and an end date one week later. Choose the default timezone. Send capacity `501` and verify it is rejected, then enter `25`.
3. Add an activity named `Read`, with unit `pages`, **Daily** frequency, target `100`, and quick amounts `25, 50, 100`. Stop the bot with Ctrl+C and restart it. Open **Manage challenges** from `/menu` and confirm the draft, dates, capacity, and activity survived.
4. Tap **Add activity**. Try the name `read` and verify it is rejected as a duplicate. Enter `Journal`, unit `entries`, **Weekly** frequency, and use target `1` with preset `1`. Try target `0` before the valid value to check validation. Open an activity to edit or remove it. Confirm a removal only for an activity you want to delete.
5. Tap **Preview & publish** and review the details. Use **Back to challenge** once and verify the status is still **Draft**. Open the preview again, tap **Confirm**, and verify the one-time access code, public challenge code, and invite link. Reopen the challenge and confirm the status is **Registration**, the invite is still visible, and dates and activities are read-only. A manager should see it under **All challenges**.
6. While registration is open, confirm you can increase capacity and rotate the access code. Rotation should keep the public code and invite link. Confirm **Cancel challenge**, then reopen it and verify the **Cancelled** status and saved activities. Use a second draft to verify **Delete draft** asks for confirmation.

Each completed challenge field and finished activity is saved. An activity that is still being entered is temporary. Editing both dates saves them together after the second date is accepted. `/start` and `/cancel` clear the current prompt, and the draft remains accessible from **Manage challenges**.

## Roles regression acceptance

1. Start the bot on the current migration head using the setup above. The migration preserves registered users and roles from earlier increments.
2. Use three Telegram accounts A, B, and C. From each, send `/start` in the bot's private chat and note the Telegram ID shown. Set `MANAGER_TELEGRAM_IDS` to A's ID and restart the bot. Send `/menu` from all three accounts. A should see **Users & roles**, **All challenges**, and the challenger buttons. B and C should see the participant menu.
3. From A, open **Users & roles** and verify all three accounts are listed. Tap **Find by Telegram ID** and send B's ID. Tap **Grant challenger**, then **Go back** and verify B is still a participant. Repeat and tap **Confirm**. Send `/menu` from B and confirm **Manage challenges** and **Create challenge** appear. C should still have the participant menu.
4. Leave B's challenger menu open. From A, open B's profile and confirm **Revoke challenger**. On B's old menu, tap **Create challenge** and expect a permission denial. Send `/menu` from B and confirm the challenger buttons are gone.
5. From A, grant B challenger access again, then confirm **Suspend user**. B's `/menu` should report suspension and offer **Help**. An old challenge button should report suspension when tapped. From A, confirm **Unsuspend user**, then verify B's challenger menu returns.
6. From A, open A's own profile and confirm it has no **Suspend user** action. Add C's ID to `MANAGER_TELEGRAM_IDS` alongside A's, restart the bot, and confirm A cannot suspend C either.
7. Change B's Telegram username or display name and send `/start` from B again. Verify there is one row for B, with the same internal ID, the new profile details, and the challenger flag still set. Inspect the audit records for the confirmed changes.

   ```powershell
   docker compose exec -T db psql -U challenge_bot -d challenge_bot -c 'SELECT id, telegram_id, username, display_name, is_challenger, suspended_at FROM users ORDER BY id'
   docker compose exec -T db psql -U challenge_bot -d challenge_bot -c 'SELECT e.action, a.telegram_id AS actor, t.telegram_id AS target, e.created_at FROM audit_events e JOIN users a ON a.id = e.actor_user_id JOIN users t ON t.id = e.target_id WHERE e.target_type = $$user$$ ORDER BY e.id'
   ```

8. Add the test bot to a temporary group. Send `/start@YourTestBotUsername` and `/menu@YourTestBotUsername` using the actual bot username. Confirm the bot stays silent. In a private chat, `/help` should list the commands, and `/cancel` should clear any pending lookup or confirmation.
9. Run the lint and test commands above. Before committing the accepted increment, run `git check-ignore .env` and review the staged file list.

## Production configuration and migrations

The [production runbook](docs/production.md) walks through Railway setup, the three-account pilot, heartbeat and queue monitoring, backup and restore, and rollback. The production image starts one worker with `python -m challenge_bot --migrate`. It holds a PostgreSQL lock while migrating and polling, and uses a separate persistent PostgreSQL service.
