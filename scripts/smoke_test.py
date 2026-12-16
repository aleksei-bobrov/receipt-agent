"""Step 0 check: can the bot save receipts, reach Telegram and reach the model?

Run it from the project folder, with the virtual environment active:

    python -m scripts.smoke_test

It prints one line per check and never prints your tokens or keys.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from collections.abc import Callable

if sys.version_info < (3, 10):
    sys.exit(f"Python 3.10 or newer is needed, but this is {sys.version.split()[0]}.")

try:
    import dotenv  # noqa: F401
    import openai  # noqa: F401
    import telegram  # noqa: F401
except ImportError as error:
    sys.exit(
        f"The package '{error.name}' isn't installed. Activate the virtual environment "
        "(source .venv/bin/activate) and run: pip install -r requirements.txt"
    )

from config import Settings, SettingsError, load_settings


class CheckFailed(Exception):
    """A check failed. The message says what to fix."""


def check_data_folder(settings: Settings) -> str:
    folder = settings.data_dir
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass  # creating a file there proves the bot can save receipts in it
    except OSError as error:
        raise CheckFailed(
            f"can't write to {folder} ({error}). Check who owns the folder, or set DATA_DIR."
        ) from None
    count = len(list(folder.glob("expenses_*.csv")))
    return f"{folder} is writable ({count} expense file{'' if count == 1 else 's'} so far)"


def check_telegram(settings: Settings) -> str:
    from telegram import Bot
    from telegram.error import InvalidToken, NetworkError

    async def get_bot_user():
        async with Bot(settings.telegram_bot_token) as bot:
            return await bot.get_me()

    try:
        me = asyncio.run(get_bot_user())
    except InvalidToken:
        raise CheckFailed(
            "Telegram rejected TELEGRAM_BOT_TOKEN. Copy the bot's token from BotFather again."
        ) from None
    except NetworkError as error:
        raise CheckFailed(
            f"couldn't reach Telegram ({error}). Check the internet connection."
        ) from None
    return f"connected as @{me.username}"


def check_model(settings: Settings) -> str:
    from openai import APIConnectionError, APIStatusError, AuthenticationError, OpenAI

    client = OpenAI(base_url=settings.model_base_url, api_key=settings.model_api_key, timeout=60)
    try:
        response = client.chat.completions.create(
            model=settings.model_name,
            messages=[{"role": "user", "content": "Reply with just the word OK."}],
        )
    except AuthenticationError:
        raise CheckFailed("the API rejected MODEL_API_KEY. Copy the key again.") from None
    except APIConnectionError as error:
        raise CheckFailed(f"couldn't reach {settings.model_base_url} ({error}).") from None
    except APIStatusError as error:
        raise CheckFailed(
            f"the API answered {error.status_code}: {error.message}. Check that MODEL_NAME is "
            "a model ID your provider offers (for OpenRouter, see openrouter.ai/models) and "
            "that the key has credits left."
        ) from None

    if not response.choices:
        raise CheckFailed(f"{settings.model_name} sent back no answer. Try another MODEL_NAME.")
    reply = (response.choices[0].message.content or "").strip()
    usage = response.usage
    tokens = (
        f"{usage.prompt_tokens} tokens in, {usage.completion_tokens} out"
        if usage
        else "no token count"
    )
    return f"{settings.model_name} replied {reply[:30]!r} ({tokens})"


def redact(text: str, settings: Settings) -> str:
    """Replace tokens and keys with *** so they never reach the screen."""
    for secret in settings.secret_values():
        text = text.replace(secret, "***")
    return text


def run_check(name: str, check: Callable[[Settings], str], settings: Settings) -> bool:
    """Run one check, print OK or FAIL, and return True if it passed."""
    try:
        result = check(settings)
    except CheckFailed as error:
        message = str(error)
    except Exception as error:  # anything unexpected: report it instead of crashing
        message = f"{type(error).__name__}: {error}"
    else:
        print(f"OK    {name}: {redact(result, settings)}")
        return True
    print(f"FAIL  {name}: {redact(message, settings)}")
    return False


def main() -> int:
    print("Checking .env, the data folder, Telegram and the model...\n")
    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"FAIL  .env:\n{error}")
        return 1
    print(
        f"OK    .env: all settings found (time zone {settings.timezone.key}, "
        f"{settings.daily_limit_per_user} receipts per user per day)"
    )

    checks = [
        ("Data folder", check_data_folder),
        ("Telegram", check_telegram),
        ("Model", check_model),
    ]
    results = [run_check(name, check, settings) for name, check in checks]

    if all(results):
        print("\nAll good: Step 0 is done.")
        return 0
    print("\nFix the FAIL lines above and run this again.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
