"""Step 3: the Telegram bot, a thin layer around the agent.

Run it from the project folder, with the virtual environment active:

    python -m interfaces.telegram_bot

It turns Telegram messages into agent.handle_message() calls, and the replies
back into Telegram messages with buttons. All the receipt logic lives in the
agent; this file only knows Telegram. It uses polling, so it needs no domain
or open port. Photos are downloaded into memory and never written to disk.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections import defaultdict
from contextlib import suppress
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from agent.agent import SEND_A_PHOTO, Agent, Reply
from config import Settings, SettingsError, load_settings

log = logging.getLogger("receipt_bot")

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # bots can't download bigger files from Telegram
HELP = (
    "Send me a photo of a receipt and I'll add it to your expenses. "
    "If something on it is unclear, I'll ask you first.\n\n"
    "/export sends your saved receipts as a CSV file for Excel, Numbers or Google Sheets."
)
OUT_OF_DATE = "This question is out of date."
NO_RECEIPTS = "You haven't saved any receipts yet. Send me a photo of one."
SOMETHING_WENT_WRONG = "Something went wrong. Please try again."


class ReceiptBot:
    def __init__(self, agent: Agent) -> None:
        self.agent = agent
        self.locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.question_message: dict[int, int] = {}  # chat id -> the last message with buttons

    def register(self, application: Application) -> None:
        application.add_handler(CommandHandler(["start", "help"], self.on_help))
        application.add_handler(CommandHandler("export", self.on_export))
        application.add_handler(MessageHandler(filters.PHOTO, self.on_photo))
        application.add_handler(MessageHandler(filters.Document.IMAGE, self.on_image_file))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_text))
        application.add_handler(CallbackQueryHandler(self.on_button))
        # Stickers, voice messages, other files, unknown commands: anything not handled above.
        application.add_handler(MessageHandler(filters.ALL, self.on_anything_else))
        application.add_error_handler(self.on_error)

    async def on_startup(self, application: Application) -> None:
        me = await application.bot.get_me()
        log.info("Bot started as @%s, using model %s", me.username, self.agent.settings.model_name)

    async def on_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(HELP)

    async def on_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        biggest = message.photo[-1]  # Telegram sends several sizes, smallest first
        await self._handle_image(update, context, biggest, message.caption)

    async def on_image_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        await self._handle_image(update, context, message.document, message.caption)

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        reply = await self._ask_agent(context, update.effective_chat.id, text=message.text)
        await self._send(message, update.effective_chat.id, reply)

    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        message = query.message
        if message is None:  # too old for Telegram to show
            await query.answer(OUT_OF_DATE)
            return
        chat_id = message.chat.id
        if self.question_message.get(chat_id) != message.message_id:
            # A button under an older question, after a newer photo or answer.
            await query.answer(OUT_OF_DATE)
            with suppress(TelegramError):
                await query.edit_message_reply_markup(reply_markup=None)
            return
        await query.answer()
        self.question_message.pop(chat_id, None)
        # Show the choice under the question. Editing the text also removes the buttons,
        # so each one works only once: Save anyway can't save twice.
        with suppress(TelegramError):
            await query.edit_message_text(f"{getattr(message, 'text', None) or ''}\n\n→ {query.data}")
        reply = await self._ask_agent(context, chat_id, text=query.data)
        await self._send(message, chat_id, reply)

    async def on_export(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        chat_id = update.effective_chat.id
        count = len(self.agent.store.rows(chat_id))
        if count == 0:
            await message.reply_text(NO_RECEIPTS)
            return
        await message.reply_document(
            document=self.agent.store.file_for(chat_id).read_bytes(),
            filename="expenses.csv",
            caption=f"Your expenses: {count} receipt{'' if count == 1 else 's'}.",
        )

    async def on_anything_else(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_message:
            await update.effective_message.reply_text(SEND_A_PHOTO)

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("A message failed", exc_info=context.error)
        if isinstance(update, Update) and update.effective_message:
            with suppress(TelegramError):
                await update.effective_message.reply_text(SOMETHING_WENT_WRONG)

    async def _handle_image(self, update: Update, context: Any, attachment: Any, caption: str | None) -> None:
        message = update.effective_message
        chat_id = update.effective_chat.id
        if (attachment.file_size or 0) > MAX_DOWNLOAD_BYTES:
            await self._send(message, chat_id, Reply(SEND_A_PHOTO))
            return
        file = await attachment.get_file()
        image = bytes(await file.download_as_bytearray())  # in memory only, never on disk
        reply = await self._ask_agent(context, chat_id, text=caption, image=image)
        await self._send(message, chat_id, reply)

    async def _ask_agent(
        self, context: Any, chat_id: int, text: str | None = None, image: bytes | None = None
    ) -> Reply:
        """Run the agent in a worker thread, so other chats aren't kept waiting."""
        async with self.locks[chat_id]:  # one message at a time per chat, in order
            typing = asyncio.create_task(self._keep_typing(context.bot, chat_id))
            await asyncio.sleep(0)  # let "typing…" go out before the agent starts
            try:
                return await asyncio.to_thread(self.agent.handle_message, chat_id, text, image)
            finally:
                typing.cancel()
                with suppress(asyncio.CancelledError):
                    await typing

    @staticmethod
    async def _keep_typing(bot: Any, chat_id: int) -> None:
        """Show "typing…" until the reply is ready. Telegram shows it for about 5 seconds a call."""
        while True:
            with suppress(TelegramError):
                await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            await asyncio.sleep(4)

    async def _send(self, message: Any, chat_id: int, reply: Reply) -> None:
        markup = None
        if reply.buttons:
            markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(button, callback_data=button) for button in reply.buttons]]
            )
        sent = await message.reply_text(reply.text, reply_markup=markup)
        if reply.buttons:
            self.question_message[chat_id] = sent.message_id
        else:
            self.question_message.pop(chat_id, None)


class RedactingFormatter(logging.Formatter):
    """Log lines with tokens and keys replaced by ***."""

    def __init__(self, settings: Settings) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.settings = settings

    def format(self, record: logging.LogRecord) -> str:
        return self.settings.redact(super().format(record))


def setup_logging(settings: Settings) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(settings))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # httpx logs every request's address at INFO, and Telegram's addresses contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> int:
    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"Fix these in .env first:\n{error}")
        return 1
    setup_logging(settings)
    bot = ReceiptBot(Agent(settings))
    application = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .concurrent_updates(True)  # different chats are handled at the same time
        .post_init(bot.on_startup)
        .build()
    )
    bot.register(application)
    application.run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])
    return 0


if __name__ == "__main__":
    sys.exit(main())
