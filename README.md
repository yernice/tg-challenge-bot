# Telegram Challenge Bot

The bot lets challengers publish private challenges with daily or weekly activities. Participants can join with an access code, log progress, and undo their own current-period entries. The implementation plan is in [SPEC.md](SPEC.md).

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

   Expect `0005_progress (head)` from Alembic, then `Connected to PostgreSQL` and aiogram polling logs from the bot. Use Ctrl+C to stop the bot. Use `docker compose stop db` to stop PostgreSQL and retain the data volume. If port 55432 is already in use, set a free `POSTGRES_PORT` and use it in `DATABASE_URL`.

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

The automated tests use simulated Telegram updates. PostgreSQL coverage includes the race for the final seat, access-code rotation, progress replay protection, concurrent logging and undo, and stale period buttons. Unit tests cover amount parsing, challenge-local midnight, and partial weeks.

If pytest reports a Windows permissions error for its temporary directory, choose a fresh one explicitly.

```powershell
$pytestTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("challenge-bot-pytest-" + (New-Guid).ToString('N'))
uv run --locked pytest --basetemp $pytestTemp
```

## Manual acceptance for progress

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

Use a persistent PostgreSQL service and set `DATABASE_URL` and `BOT_TOKEN` in the host's secret store. Use the same locked Python dependencies, apply `uv run --locked alembic upgrade head` before launch, and run one `uv run --locked python -m challenge_bot` process per token. Stop the old polling process before starting its replacement.

Downgrading to `0004_enrollment` drops progress entries and undo history. Downgrading further removes the associated enrollment and challenge data. Verify downgrades only on disposable databases. Before applying schema changes to a database with user data, take a backup. Prefer a corrective upgrade for a forward fix, or restore the backup to a separate database and verify it before switching the bot over.
