"""Settings for the receipt agent, read from the .env file.

Every part of the project (the agent, the Telegram bot, the scripts and the
tests) loads its settings here, so the names match .env.example in one place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent

# Used when a setting is left empty in .env.
DEFAULT_MODEL_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_DATA_DIR = "data"
DEFAULT_DAILY_LIMIT_PER_USER = 20
DEFAULT_TIMEZONE = "UTC"


class SettingsError(Exception):
    """One or more settings are missing or can't be used."""


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    model_name: str
    model_api_key: str
    model_base_url: str
    data_dir: Path
    daily_limit_per_user: int
    timezone: ZoneInfo

    def secret_values(self) -> list[str]:
        """Values that must never be printed or written to a log.

        Very short values are skipped: they can't be real keys, and hiding them would
        garble ordinary words (a key "k" would turn "tokens" into "to***ens").
        """
        return [value for value in (self.telegram_bot_token, self.model_api_key) if len(value) >= 8]

    def redact(self, text: str) -> str:
        """Replace tokens and keys in text with ***, before it's printed or logged."""
        for secret in self.secret_values():
            text = text.replace(secret, "***")
        return text


def load_settings(env_file: Path | None = None) -> Settings:
    """Read .env and the environment, check every value and return the settings.

    Raises SettingsError listing all the problems at once, so they can be fixed
    in one go. A variable already set in the environment wins over .env.
    """
    env_path = env_file or PROJECT_ROOT / ".env"
    if env_path.is_file():
        load_dotenv(env_path)

    problems: list[str] = []

    def required(name: str) -> str:
        value = os.getenv(name, "").strip()
        if not value:
            problems.append(f"{name} is empty")
        return value

    def optional(name: str, default: str) -> str:
        return os.getenv(name, "").strip() or default

    telegram_bot_token = required("TELEGRAM_BOT_TOKEN")
    model_name = required("MODEL_NAME")
    model_api_key = required("MODEL_API_KEY")

    data_dir = Path(optional("DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir  # relative to the project folder

    limit_text = optional("DAILY_LIMIT_PER_USER", str(DEFAULT_DAILY_LIMIT_PER_USER))
    try:
        daily_limit_per_user = int(limit_text)
    except ValueError:
        daily_limit_per_user = 0
    if daily_limit_per_user < 1:
        problems.append(f"DAILY_LIMIT_PER_USER must be a whole number above 0, not {limit_text!r}")

    timezone_name = optional("TIMEZONE", DEFAULT_TIMEZONE)
    try:
        timezone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        problems.append(f"TIMEZONE {timezone_name!r} isn't a time zone name like Europe/Berlin")
        timezone = ZoneInfo(DEFAULT_TIMEZONE)

    if problems:
        if not env_path.is_file():
            problems.insert(0, f"there's no .env file at {env_path}: copy .env.example to .env")
        raise SettingsError("\n".join(f"  - {problem}" for problem in problems))

    return Settings(
        telegram_bot_token=telegram_bot_token,
        model_name=model_name,
        model_api_key=model_api_key,
        model_base_url=optional("MODEL_BASE_URL", DEFAULT_MODEL_BASE_URL),
        data_dir=data_dir,
        daily_limit_per_user=daily_limit_per_user,
        timezone=timezone,
    )
