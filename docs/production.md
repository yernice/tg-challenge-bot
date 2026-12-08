# Production deployment and acceptance

The worker uses long polling in a single container. It connects directly to PostgreSQL over Railway's private network and keeps no durable data on the worker's filesystem.

## 1. Prepare an approved release

1. Run the [local checks](../README.md#automated-checks). The [notification walkthrough](../README.md#manual-acceptance-for-notifications-in-git-bash) covers live Telegram behavior locally.
2. Review the Increment 7 changes, commit them on `increment-7-production`, and push the branch. Pause after `git diff --cached --stat` to review the staged files before committing. Wait for the **CI** workflow on GitHub to pass. The workflow uses a fresh PostgreSQL 16 service and fake Telegram.

   ```bash
   git switch increment-7-production
   git status --short
   git check-ignore .env .env.production
   git add -- .
   git diff --cached --stat
   git commit -m "Prepare challenge bot for production"
   git push -u origin increment-7-production
   ```

3. In Telegram, open BotFather and use `/newbot` to make a separate bot for the hosted pilot. Identify the manager account's numeric ID using `/menu` on the local bot or the hosted bot after startup. Choose a public Telegram username to handle privacy and deletion requests. Confirm the host plan and budget before creating services. [BotFather setup](https://core.telegram.org/bots/features#botfather) · [Railway plans](https://docs.railway.com/pricing/plans)

## 2. Deploy on Railway

1. Create a Railway project. Add a **PostgreSQL** service on PostgreSQL 16 or newer, with its persistent data volume attached. Keep the database private. Add an empty service named **ChallengeBot** in the same environment and region. [Railway PostgreSQL](https://docs.railway.com/databases/postgresql) · [Railway services](https://docs.railway.com/services)
2. In **ChallengeBot → Variables**, set the following values. Enter tokens and connection settings in the dashboard. Use Railway's reference selector for the database URL if your database service has a different name.

   | Variable | Value |
   | --- | --- |
   | `BOT_TOKEN` | The hosted bot's BotFather token |
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
   | `MANAGER_TELEGRAM_IDS` | The manager's numeric Telegram ID or comma-separated IDs |
   | `PRIVACY_CONTACT` | The operator's public Telegram username |
   | `DEFAULT_TIMEZONE` | `Asia/Almaty` or the desired IANA timezone |
   | `LOG_LEVEL` | `INFO` |
   | `RAILWAY_DEPLOYMENT_OVERLAP_SECONDS` | `0` |
   | `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | `40` |

   The application converts a plain `postgresql://` URL to the locked asyncpg driver. The draining window lets the running worker finish an in-flight send and release its database lock after SIGTERM. [Private variable references](https://docs.railway.com/platform/best-practices) · [Deployment teardown](https://docs.railway.com/deployments/deployment-teardown)

3. In **ChallengeBot → Settings**, connect the GitHub repository. Select the approved release branch, initially `increment-7-production`. Enable **Wait for CI** for subsequent deploys. Keep **one replica**, switch **Serverless** off, and set restart policy to **On Failure** with up to 10 retries. Leave the start command unset so Railway uses the Dockerfile command. Leave the HTTP healthcheck and public domain unset. [GitHub deploys](https://docs.railway.com/deployments/github-autodeploys) · [Dockerfile startup](https://docs.railway.com/builds/build-and-start-commands) · [Serverless settings](https://docs.railway.com/deployments/serverless) · [Restart policy](https://docs.railway.com/deployments/restart-policy)
4. Stop any earlier bot process that uses this token or the same database. Start the deployment. Open the **ChallengeBot** deployment logs and check for `Database migrations are current`, `Start polling`, and `Reminder heartbeat`. On later deployments the replacement may log `Waiting for the previous bot process to stop` before it takes the database lock, applies migrations, and begins polling. Allow brief downtime while the worker changes over. [Railway log viewer](https://docs.railway.com/observability/logs)
5. Send `/start` in the hosted bot's private Telegram chat. Verify the manager menu appears and `/privacy` shows the correct account for requests. Check `/menu` from an ordinary participant account. Leave the worker running during the pilot.
6. Continue to the pilot. Once the pilot has progress and sent reminders, create a PostgreSQL archive and verify it using [the backup and restore drill](#5-back-up-and-restore-into-a-disposable-database). Take a fresh archive before future schema changes. If your Railway plan includes scheduled volume backups, you can enable them as an additional recovery option. If **Backups** prompts for a plan upgrade, use the PostgreSQL archive on your current plan. [Railway volume backups](https://docs.railway.com/volumes/backups)

## 3. Pilot with three Telegram accounts

1. From accounts A, B, and C, send `/start` in private chats with the hosted bot. A is the configured manager. From A, publish a small challenge that starts tomorrow in the chosen timezone. Add a daily activity **Read**, unit **pages**, target **100**, and presets `25, 50, 100`. Share its invite and access code privately. Join from all three accounts before the start date.
2. On the start date, confirm each account receives a start notice. Record `150` for A using **+100** and **+50**, and `50` for B using **+50**. Leave C at zero. From B, open **Team progress**. Confirm raw progress is `200`, credited progress is `150/300`, and the panel shows no participant names or individual totals.
3. In Railway, restart the **ChallengeBot** deployment. Check that the logs show the worker stopping and then starting again. From B, use `/menu` and reopen the dashboard. Confirm `50/100` is still there and the start notice was not repeated.
4. At 12:00 and 20:00 in the challenge's timezone, confirm B and C each receive one daily reminder with their own remaining amount if their goals are still incomplete. Have A complete the daily goal before noon, then verify A receives neither reminder. Restart the worker once the reminders arrive and check that the reminder for that time does not repeat.
5. Withdraw C, then open **Team progress** from B again. The participant aggregate should be hidden with two joined accounts. From A, open **Manage challenges → the pilot challenge → Participants → B → Participant progress** and verify A can see B's authorized individual progress. Run the restore drill below and record the result before inviting a wider group.

## 4. Read worker logs and handle an incident

At `LOG_LEVEL=INFO`, search deployment logs for `Reminder heartbeat`. A heartbeat follows each completed reminder cycle, normally about once a minute. `queue_depth` counts queued or claimed jobs currently inside their delivery window. `oldest_due_seconds` measures how long the oldest such job has been due. An empty queue reports zero for both values.

- Investigate if the heartbeat is absent for five minutes or `oldest_due_seconds` stays above 180 across multiple cycles. Check deployment state, PostgreSQL connectivity, and whether Telegram requests are repeatedly failing. A busy delivery cycle can temporarily delay its heartbeat.
- `Lost the PostgreSQL polling connection` means the process is shutting down so it does not keep polling without its database lock. Verify that Railway restarts it and another process has not been pointed at the same database or token.
- If the worker cannot start, check the most recent deployment for its migration and startup logs. Confirm the private database reference and token in **Variables**. A Railway **Active** status means the container started. Polling and heartbeat logs plus a successful private `/menu` confirm the bot is responding.
- If a participant blocked the bot, ask them to unblock it and send `/start`. A run that was interrupted after a successful Telegram send can exceptionally repeat that notice. Track unexpected duplicate deliveries by challenge and notice type.

Use the [Railway log viewer](https://docs.railway.com/observability/logs) for these checks. Project-level crash or deployment alerts can be routed through [Railway observability](https://docs.railway.com/observability) if the operator has configured a destination.

## 5. Back up and restore into a disposable database

This drill uses PostgreSQL's `pg_dump` over a private Railway connection. The archive is a file you can restore to a separate database with `pg_restore`. [PostgreSQL dump and restore](https://www.postgresql.org/docs/16/backup-dump.html)

Archive files contain participant data. Store them in restricted, encrypted storage outside the repository. Use a PostgreSQL client of the same major version as the source, or a supported newer version. If you need the tools, install PostgreSQL's **Command Line Tools** and ensure `pg_dump --version` and `pg_restore --version` work. Install the Railway CLI for the private tunnel. [PostgreSQL downloads](https://www.postgresql.org/download/) · [Railway CLI](https://docs.railway.com/cli)

On Windows with Node.js installed, run `npm.cmd install --global @railway/cli` in PowerShell. Open a fresh Git Bash window at the repository root and run `railway --version` before signing in. In PowerShell, use `railway.cmd` if the execution policy blocks the PowerShell launcher. [Node.js downloads](https://nodejs.org/en/download) · [Railway CLI installation](https://docs.railway.com/cli#installing-the-cli)

1. In a terminal, run `railway login` and complete sign-in in your browser. Run `railway link` and select the project and environment. Start the database tunnel with the database service's name. Leave the terminal open while the tunnel runs. It displays private credentials, so keep its output local. [Railway tunnel commands](https://docs.railway.com/cli/connect)

   ```bash
   railway login
   railway link
   railway connect Postgres --ssh --tunnel-only
   ```

2. Open a second Git Bash window. If you installed PostgreSQL in the standard Windows location, add its `bin` folder to this window's PATH. Replace `18` with your installed PostgreSQL major version if needed. Verify all three commands print their versions before continuing.

   ```bash
   export PATH="/c/Program Files/PostgreSQL/18/bin:$PATH"
   psql --version && pg_dump --version && pg_restore --version
   ```

   In the same window, enter the tunnel port, username, and database name shown by Railway in the prompts below. Run each `read` command individually. The PostgreSQL client prompts for the database password. Check that the displayed major version is 16 or newer. The dump goes to your personal folder.

   ```bash
   read -r -p 'Tunnel port: ' tunnel_port
   read -r -p 'Database username: ' db_user
   read -r -p 'Database name: ' db_name
   source_version="$(PGSSLMODE=require psql --host=127.0.0.1 --port="$tunnel_port" --username="$db_user" --dbname="$db_name" --password --no-align --tuples-only -c 'SHOW server_version_num')" &&
     pg_major="$((source_version / 10000))" &&
     printf 'Hosted PostgreSQL major version: %s\n' "$pg_major"
   umask 077
   dump_file="$HOME/challenge-bot-$(date +%Y%m%d-%H%M%S).pgdump"
   PGSSLMODE=require pg_dump --host=127.0.0.1 --port="$tunnel_port" --username="$db_user" --dbname="$db_name" --password --format=custom --no-owner --no-acl --file="$dump_file" &&
     pg_restore --list "$dump_file"
   ```

3. In that same second Git Bash window with Docker Desktop running, start a disposable PostgreSQL container of the same major version. It has no network access and no connection to Telegram.

   ```bash
   restore_container="challenge-bot-restore-$(date +%s)"
   docker run --detach --name "$restore_container" --network none --env POSTGRES_HOST_AUTH_METHOD=trust --env POSTGRES_DB=challenge_bot_restore "postgres:$pg_major"
   docker exec "$restore_container" pg_isready -h 127.0.0.1 -U postgres -d challenge_bot_restore
   ```

   Repeat the last command until it reports **accepting connections**. Restore the archive.

   ```bash
   docker exec -i "$restore_container" pg_restore -U postgres --single-transaction --exit-on-error --no-owner --no-acl -d challenge_bot_restore < "$dump_file"
   ```

4. Verify the Alembic revision and compare the restored counts to the source at backup time. Include progress entries and sent notices in the drill. The query also compares the sum of recorded amounts to catch discrepancies with matching row counts. Use a quiet window for the drill so writes do not affect the comparison.

   ```bash
   query="SELECT (SELECT version_num FROM alembic_version) AS revision, (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM challenges) AS challenges, (SELECT count(*) FROM memberships) AS memberships, (SELECT count(*) FROM progress_entries) AS progress_entries, (SELECT sum(amount) FROM progress_entries) AS recorded_amounts, (SELECT count(*) FROM notification_outbox WHERE status = 'SENT') AS sent_notices"
   PGSSLMODE=require psql --host=127.0.0.1 --port="$tunnel_port" --username="$db_user" --dbname="$db_name" --password --set=ON_ERROR_STOP=1 -c "$query"
   docker exec "$restore_container" psql -U postgres -d challenge_bot_restore --set=ON_ERROR_STOP=1 -c "$query"
   ```

5. Record the archive timestamp, revision, comparison results, and elapsed restore time. Stop the tunnel with **Ctrl+C** in its terminal. In the second window, run `docker stop "$restore_container"` to stop the disposable database. When you are done with that restored copy, run `docker rm --volumes "$restore_container"` to remove it. Retain the archive according to your data-handling policy.

## 6. Roll back or recover

1. Record the failing commit SHA, database revision, and latest verified archive. For a code-only failure with the same schema revision, use the last known good deployment in Railway. Review its variables before confirming a rollback because Railway can restore the previous variables together with the image. Verify polling, heartbeat, and one private Telegram interaction after it starts. [Railway rollback](https://docs.railway.com/deployments/deployment-actions)
2. If the old image and current schema are incompatible, use a corrective migration if the database is intact. For recovery from data loss, stop the worker, preserve the current database, restore the last verified archive into a fresh database, and verify that database before updating the service reference. Start exactly one worker against the recovered database. Review changes after the archive time and account for notices that may already have been sent after it was taken.
3. Test destructive migration downgrades only on disposable data. Downgrading to `0006_notifications` removes noon reminder jobs and their delivery history. Downgrading to `0005_progress` removes notification settings, reachability state, and the rest of the outbox history. Downgrading to `0004_enrollment` also removes progress and undo history.

Before wider rollout, agree who handles privacy requests and how long to retain participant data, including backup copies. A starting policy for review is 180 days after a challenge ends. Deletion and anonymization are operator-managed in this version.
