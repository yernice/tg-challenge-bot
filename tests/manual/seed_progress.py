"""Prepare a disposable database for the Telegram bot walkthroughs."""

import argparse
import asyncio
import os
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker

from challenge_bot.config import DatabaseSettings
from challenge_bot.db.session import create_engine
from challenge_bot.domain.challenges import MAX_CAPACITY, ActivityField, ChallengeField
from challenge_bot.domain.users import MAX_TELEGRAM_ID, Role, UserError, UserErrorReason
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.users import UserService


async def seed(database_url: str, telegram_ids: list[int], zone: ZoneInfo, name: str) -> None:
    owner = telegram_ids[0]
    settings = DatabaseSettings(database_url=SecretStr(database_url), _env_file=None)
    engine = create_engine(settings)
    try:
        sessions = async_sessionmaker(engine)
        users = UserService(sessions, frozenset({owner}))
        for telegram_id in telegram_ids:
            try:
                await users.require_access(telegram_id, Role.PARTICIPANT)
            except UserError as error:
                if error.reason == UserErrorReason.REGISTRATION_REQUIRED:
                    raise SystemExit(
                        f"Telegram ID {telegram_id} must send /start while the bot is "
                        "connected to this same test database. Stop the bot and retry the seed."
                    ) from None
                raise
        today = datetime.now(UTC).astimezone(zone).date()
        before_start = datetime.combine(today - timedelta(days=1), time(12), zone).astimezone(UTC)

        def clock() -> datetime:
            return before_start

        challenges = ChallengeService(sessions, users, zone.key, clock=clock)
        memberships = MembershipService(sessions, users, clock=clock)
        draft = await challenges.create_draft(owner, name)
        challenge_id = draft.summary.id
        await challenges.set_dates(
            owner, challenge_id, today.isoformat(), (today + timedelta(days=6)).isoformat()
        )
        await challenges.set_field(
            owner, challenge_id, ChallengeField.CAPACITY, str(max(2, len(telegram_ids)))
        )
        for activity_name, unit, frequency, target, presets in (
            ("Read", "pages", "DAILY", "100", "33, 100"),
            ("Journal", "entries", "WEEKLY", "1", "1"),
        ):
            draft = await challenges.add_activity(
                owner,
                challenge_id,
                {
                    ActivityField.NAME: activity_name,
                    ActivityField.DESCRIPTION: "",
                    ActivityField.UNIT: unit,
                    ActivityField.FREQUENCY: frequency,
                    ActivityField.TARGET: target,
                    ActivityField.QUICK_AMOUNTS: presets,
                },
            )
        result = await challenges.publish(owner, challenge_id, draft.revision)
        for telegram_id in telegram_ids:
            await memberships.join(telegram_id, challenge_id, result.access_code)
        print(f"Seeded {name}, challenge {challenge_id}, starting {today} in {zone.key}.")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram-id", type=int, action="append", required=True)
    parser.add_argument("--timezone", default="Asia/Almaty")
    parser.add_argument("--name", help="override the default test challenge name")
    args = parser.parse_args()
    telegram_ids: list[int] = args.telegram_id
    if any(not 0 < value <= MAX_TELEGRAM_ID for value in telegram_ids):
        parser.error("use the numeric Telegram IDs shown by /start")
    if len(telegram_ids) > MAX_CAPACITY or len(set(telegram_ids)) != len(telegram_ids):
        parser.error("provide distinct Telegram IDs within the challenge capacity")
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        parser.error("set TEST_DATABASE_URL to a disposable, migrated database")
    try:
        zone = ZoneInfo(args.timezone)
    except (ZoneInfoNotFoundError, ValueError, UnicodeError):
        parser.error("use a valid IANA timezone")
    default_name = "Progress acceptance" if len(telegram_ids) == 1 else "Statistics acceptance"
    asyncio.run(seed(database_url, telegram_ids, zone, args.name or default_name))


if __name__ == "__main__":
    main()
