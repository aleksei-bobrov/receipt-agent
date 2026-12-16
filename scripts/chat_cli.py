"""Step 2: chat with the agent in the terminal, without Telegram.

Run it from the project folder, with the virtual environment active:

    python -m scripts.chat_cli
    python -m scripts.chat_cli --model provider/model-name

Type a photo's path to send it, like evals/receipts/receipt_03.jpg, or any
other text to answer the bot. Buttons show as [Yes] [Edit]: type the word to
press one. Type quit to stop. Receipts are saved in data/ under chat 0, the
same way the bot saves them. Every photo means one or more model requests.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent.agent import Agent
from agent.images import PHOTO_SUFFIXES
from config import SettingsError, load_settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Chat with the receipt agent in the terminal.")
    parser.add_argument("--model", help="model ID to use instead of MODEL_NAME from .env")
    parser.add_argument("--chat-id", type=int, default=0, help="which chat's file to use (default 0)")
    args = parser.parse_args()

    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"Fix these in .env first:\n{error}")
        return 1
    agent = Agent(settings, model=args.model)
    print("Type a photo's path to send it, or text to answer. Type quit to stop.")

    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if line.lower() in {"quit", "exit"}:
            return 0
        if not line:
            continue
        path = Path(line).expanduser()
        if path.suffix.lower() in PHOTO_SUFFIXES:
            if not path.is_file():
                print(f"There's no photo at {path}.")
                continue
            reply = agent.handle_message(args.chat_id, image=path.read_bytes())
        else:
            reply = agent.handle_message(args.chat_id, text=line)
        buttons = "   " + "  ".join(f"[{button}]" for button in reply.buttons) if reply.buttons else ""
        print(f"Bot: {reply.text}{buttons}")


if __name__ == "__main__":
    sys.exit(main())
