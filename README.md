# Telegram Challenge Bot

Increment 0 sets up private-chat registration, PostgreSQL, and the development workflow. The implementation plan is in [SPEC.md](SPEC.md).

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

   Expect `0001_create_users (head)` from Alembic, then `Connected to PostgreSQL` and aiogram polling logs from the bot. Use Ctrl+C to stop the bot. Use `docker compose stop db` to stop PostgreSQL and retain the data volume. If port 55432 is already in use, set a free `POSTGRES_PORT` and use it in `DATABASE_URL`.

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

The settings and Telegram routing tests run without a live token. The PostgreSQL tests exercise the connection and confirm that registering again with a fresh connection pool updates the existing user.

If pytest reports a Windows permissions error for its temporary directory, choose a fresh one explicitly.

```powershell
$pytestTemp = Join-Path ([System.IO.Path]::GetTempPath()) ("challenge-bot-pytest-" + (New-Guid).ToString('N'))
uv run --locked pytest --basetemp $pytestTemp
```

## Manual acceptance

1. Start the bot against a clean local database using the commands above. Confirm that Alembic reaches `0001_create_users (head)`.
2. Open the test bot in a private Telegram chat. Send `/start` and confirm you get a registration reply. Send `/help` and confirm it lists the three supported commands. Send `/cancel` and confirm it acknowledges clearing input.
3. In a second PowerShell window at the repository root, inspect the persisted row.

   ```powershell
   docker compose exec -T db psql -U challenge_bot -d challenge_bot -c 'SELECT id, telegram_id, username, display_name, created_at, updated_at FROM users ORDER BY id;'
   ```

   On a fresh database used by one test account, expect one row. Record its `id`, `telegram_id`, and `created_at`.
4. Press Ctrl+C in the bot terminal. Confirm the process returns to the prompt, then restart it with `uv run --locked python -m challenge_bot`. Send `/start` again and repeat the SQL query. Confirm there is still one row with the same `id`, `telegram_id`, and `created_at`. The `updated_at` value should advance. If you change your Telegram display name before the second `/start`, verify that the row shows the new name.
5. Add the test bot to a temporary Telegram group. Send `/start@YourTestBotUsername`, `/help@YourTestBotUsername`, and `/cancel@YourTestBotUsername` using the actual bot username. Confirm the bot stays silent and the user row is unchanged.
6. Run the lint and test commands above. Before committing the accepted increment, run `git check-ignore .env` and review the staged file list. Include `uv.lock` and the root `SPEC.md`. The originally supplied `telegram_challenge_bot_mvp.md` is the source copy.

## Production configuration and migrations

Use a persistent PostgreSQL service and set `DATABASE_URL` and `BOT_TOKEN` in the host's secret store. Use the same locked Python dependencies, apply `uv run --locked alembic upgrade head` before launch, and run one `uv run --locked python -m challenge_bot` process per token. Stop the old polling process before starting its replacement.

The initial migration's downgrade drops the `users` table. Verify `alembic downgrade base` only on a disposable database. Before applying schema changes to a database with user data, take a backup. Prefer a corrective upgrade for a forward fix, or restore the backup to a separate database and verify it before switching the bot over.
