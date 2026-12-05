"""Prepare a disposable database for the Telegram progress walkthrough."""

import argparse
import asyncio
import os
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker

from challenge_bot.config import DatabaseSettings
from challenge_bot.db.session import create_engine
from challenge_bot.domain.challenges import ActivityField, ChallengeField
from challenge_bot.domain.users import MAX_TELEGRAM_ID
from challenge_bot.services.challenges import ChallengeService
from challenge_bot.services.memberships import MembershipService
from challenge_bot.services.users import UserService


async def seed(database_url: str, telegram_id: int, zone: ZoneInfo) -> None:
    settings = DatabaseSettings(database_url=SecretStr(database_url), _env_file=None)
    engine = create_engine(settings)
    try:
        sessions = async_sessionmaker(engine)
        users = UserService(sessions, frozenset({telegram_id}))
        await users.get_profile(telegram_id)
        today = datetime.now(UTC).astimezone(zone).date()
        before_start = datetime.combine(today - timedelta(days=1), time(12), zone).astimezone(UTC)

        def clock() -> datetime:
            return before_start

        challenges = ChallengeService(sessions, users, zone.key, clock=clock)
        memberships = MembershipService(sessions, users, clock=clock)
        draft = await challenges.create_draft(telegram_id, "Progress acceptance")
        challenge_id = draft.summary.id
        await challenges.set_dates(
            telegram_id, challenge_id, today.isoformat(), (today + timedelta(days=6)).isoformat()
        )
        await challenges.set_field(telegram_id, challenge_id, ChallengeField.CAPACITY, "2")
        for name, unit, frequency, target, presets in (
            ("Read", "pages", "DAILY", "100", "33, 100"),
            ("Journal", "entries", "WEEKLY", "1", "1"),
        ):
            draft = await challenges.add_activity(
                telegram_id,
                challenge_id,
                {
                    ActivityField.NAME: name,
                    ActivityField.DESCRIPTION: "",
                    ActivityField.UNIT: unit,
                    ActivityField.FREQUENCY: frequency,
                    ActivityField.TARGET: target,
                    ActivityField.QUICK_AMOUNTS: presets,
                },
            )
        result = await challenges.publish(telegram_id, challenge_id, draft.revision)
        await memberships.join(telegram_id, challenge_id, result.access_code)
        print(
            f"Seeded Progress acceptance, challenge {challenge_id}, starting {today} in {zone.key}."
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--timezone", default="Asia/Almaty")
    args = parser.parse_args()
    if not 0 < args.telegram_id <= MAX_TELEGRAM_ID:
        parser.error("use the numeric Telegram ID shown by /start")
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        parser.error("set TEST_DATABASE_URL to a disposable, migrated database")
    try:
        zone = ZoneInfo(args.timezone)
    except (ZoneInfoNotFoundError, ValueError, UnicodeError):
        parser.error("use a valid IANA timezone")
    asyncio.run(seed(database_url, args.telegram_id, zone))


if __name__ == "__main__":
    main()
