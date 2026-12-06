import re
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram.utils.token import TokenValidationError, validate_token
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from challenge_bot.domain.users import MAX_TELEGRAM_ID

type ManagerId = Annotated[int, Field(gt=0, le=MAX_TELEGRAM_ID)]


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("Use a PostgreSQL URL that names a database") from None
        if url.drivername not in ("postgresql", "postgresql+asyncpg") or not url.database:
            raise ValueError("Use a PostgreSQL URL that names a database")
        if url.drivername == "postgresql":
            return SecretStr(
                url.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
            )
        return value


class Settings(DatabaseSettings):
    bot_token: SecretStr
    manager_telegram_ids: Annotated[frozenset[ManagerId], NoDecode] = frozenset()
    default_timezone: str = "Asia/Almaty"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    privacy_contact: str = ""

    @field_validator("bot_token")
    @classmethod
    def validate_bot_token(cls, value: SecretStr) -> SecretStr:
        try:
            validate_token(value.get_secret_value())
        except TokenValidationError:
            raise ValueError("Use a Telegram bot token issued by BotFather") from None
        return value

    @field_validator("manager_telegram_ids", mode="before")
    @classmethod
    def parse_manager_ids(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if not value.strip():
            return ()
        ids = [item.strip() for item in value.split(",")]
        if not all(item.isascii() and item.isdecimal() for item in ids):
            raise ValueError("Use comma-separated positive Telegram user IDs")
        return ids

    @field_validator("default_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Use an IANA timezone such as Asia/Almaty") from None
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("privacy_contact")
    @classmethod
    def validate_privacy_contact(cls, value: str) -> str:
        contact = value.strip().removeprefix("@")
        if contact and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", contact):
            raise ValueError("Use a public Telegram username for privacy requests")
        return contact
