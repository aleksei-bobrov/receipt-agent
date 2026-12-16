"""The agent core. handle_message() is its one entry point.

Every interface calls it the same way: the Telegram bot, the terminal chat
and the tests.

    agent = Agent(load_settings())
    reply = agent.handle_message(chat_id, image=photo_bytes)
    print(reply.text, reply.buttons)

It knows nothing about Telegram. It reads the photo with the model, lets the
model call the tools, keeps one unfinished receipt per chat while it waits
for the user's answer, and returns the reply text and the buttons to show.
Steps that need no judgement are plain code: the reply after a save, the
duplicate question, and the Edit, Save anyway and Skip buttons.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from agent.checks import Receipt
from agent.images import NotAnImageError, prepare_image
from agent.llm import ModelReply, call_model, image_part
from agent.prompt import SYSTEM_PROMPT
from agent.run_log import RunRecord
from agent.tools import TOOL_DEFINITIONS, ToolContext, run_tool
from config import PROJECT_ROOT, Settings
from storage.expenses import ExpenseStore

log = logging.getLogger("agent")

MAX_TOOL_CALLS = 6  # per message, from the requirements
LOG_FILE = PROJECT_ROOT / "logs" / "runs.jsonl"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

YES_EDIT = ["Yes", "Edit"]
SAVE_ANYWAY_SKIP = ["Save anyway", "Skip"]

SEND_A_PHOTO = "Send a photo of a receipt."
TYPE_THE_VALUE = "Type the right value."
SKIPPED = "Skipped. Nothing was saved."
CHOOSE_SAVE_OR_SKIP = "Press Save anyway or Skip."
COULDNT_READ = "Couldn't read the receipt right now. Try again in a minute."
COULDNT_SAVE = "Couldn't save right now. Try again in a minute."
COULDNT_FINISH = "Sorry, I couldn't finish this receipt. Please send the photo again."
DAILY_LIMIT = "You've reached today's limit of {limit}. Please try again tomorrow."

# Replies the prompt asks for word for word. They end the conversation about this photo.
FINAL_REPLIES = ("that doesn't look like a receipt", "please send one receipt per photo")
# A question that starts with one of these can be answered with Yes.
YES_NO_STARTS = {"is", "are", "was", "were", "do", "does", "did", "should", "can", "could",
                 "would", "will", "has", "have", "may"}

ModelCall = Callable[..., ModelReply]


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: list[str] = field(default_factory=list)


@dataclass
class Pending:
    """A receipt waiting for the user's answer."""

    messages: list[dict[str, Any]]  # the conversation with the model so far, photo included
    receipt: Receipt | None  # the latest checked fields
    waiting_for: str  # "answer", "edit" (a typed value after Edit) or "duplicate"


class Agent:
    def __init__(
        self,
        settings: Settings,
        store: ExpenseStore | None = None,
        model_call: ModelCall = call_model,
        model: str | None = None,
        clock: Callable[[], datetime] | None = None,
        log_file: Path = LOG_FILE,
    ) -> None:
        self.settings = settings
        self.store = store or ExpenseStore(settings.data_dir)
        self.model_call = model_call
        self.model = model  # None means MODEL_NAME from .env
        self.clock = clock or (lambda: datetime.now(settings.timezone))
        self.log_file = log_file
        self.pending: dict[int, Pending] = {}  # unfinished receipts, in memory, one per chat
        self.photos_today: dict[tuple[int, date], int] = {}
        self._count_lock = threading.Lock()  # the bot handles several chats at once

    def handle_message(
        self, chat_id: int, text: str | None = None, image: bytes | None = None
    ) -> Reply:
        """Handle one message from a user: a photo (with an optional caption) or a text answer."""
        started = time.monotonic()
        record = RunRecord(
            chat_id, "photo" if image is not None else "text", self.model or self.settings.model_name
        )
        try:
            if image is not None:
                reply = self._new_photo(chat_id, text, image, record)
            else:
                reply = self._answer(chat_id, text, record)
        except Exception as error:  # never let one message crash the bot
            self.pending.pop(chat_id, None)
            record.result = "error"
            record.error = self.settings.redact(f"{type(error).__name__}: {error}")[:300]
            log.exception("A message failed: %s", record.error)
            reply = Reply(COULDNT_FINISH)
        record.write(self.log_file, self.clock(), time.monotonic() - started)
        return reply

    def _new_photo(self, chat_id: int, caption: str | None, image: bytes, record: RunRecord) -> Reply:
        try:
            prepared = prepare_image(image)
        except NotAnImageError:
            record.result = "not_an_image"
            return Reply(SEND_A_PHOTO)

        today = self.clock().date()
        limit = self.settings.daily_limit_per_user
        with self._count_lock:
            self.photos_today = {key: n for key, n in self.photos_today.items() if key[1] == today}
            used = self.photos_today.get((chat_id, today), 0)
            if used < limit:
                self.photos_today[(chat_id, today)] = used + 1
        if used >= limit:
            record.result = "daily_limit"
            return Reply(DAILY_LIMIT.format(limit=f"{limit} receipt{'' if limit == 1 else 's'}"))

        self.pending.pop(chat_id, None)  # a new photo replaces any unfinished receipt
        text = (caption or "").strip() or "Here is the photo."
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [image_part(prepared.jpeg), {"type": "text", "text": text}]},
        ]
        return self._run(chat_id, messages, self._context(chat_id), record)

    def _answer(self, chat_id: int, text: str | None, record: RunRecord) -> Reply:
        pending = self.pending.get(chat_id)
        answer = (text or "").strip()
        if pending is None:
            record.result = "no_receipt"
            return Reply(SEND_A_PHOTO)

        word = answer.lower()
        if pending.waiting_for == "duplicate":
            if word == "save anyway":
                return self._save_anyway(chat_id, pending, record)
            if word == "skip":
                self.pending.pop(chat_id, None)
                record.result = "skipped"
                return Reply(SKIPPED)
            record.result = "waiting"
            return Reply(CHOOSE_SAVE_OR_SKIP, SAVE_ANYWAY_SKIP)
        if word in ("edit", ""):
            pending.waiting_for = "edit"
            record.result = "edit"
            return Reply(TYPE_THE_VALUE)

        # Any other answer goes back to the model, together with the unfinished receipt.
        content = f"No. The right value is: {answer}" if pending.waiting_for == "edit" else answer
        messages = pending.messages + [{"role": "user", "content": content}]
        return self._run(chat_id, messages, self._context(chat_id, user_confirmed=True), record)

    def _run(
        self, chat_id: int, messages: list[dict[str, Any]], ctx: ToolContext, record: RunRecord
    ) -> Reply:
        """The tool loop: model, tools, model, until there's a reply for the user."""
        messages = list(messages)  # the pending receipt only changes when this turn ends well
        tool_calls = 0
        while True:
            try:
                reply = self.model_call(self.settings, messages, tools=TOOL_DEFINITIONS, model=self.model)
            except Exception as error:  # no connection, rate limit, a model without tools...
                record.result = "model_error"
                record.error = self.settings.redact(f"{type(error).__name__}: {error}")[:300]
                log.warning("The model call failed: %s", record.error)
                return Reply(COULDNT_READ)
            record.add_model_call(reply)
            messages.append(reply.message)
            if not reply.tool_calls:
                return self._text_reply(chat_id, messages, ctx, reply, record)

            for call in reply.tool_calls:
                if tool_calls == MAX_TOOL_CALLS:
                    self.pending.pop(chat_id, None)
                    record.result = "too_many_tool_calls"
                    return Reply(COULDNT_FINISH)
                tool_calls += 1
                record.tools.append(call.name)
                try:
                    result = run_tool(call.name, call.arguments, ctx)
                except OSError as error:  # the expense file couldn't be read or written
                    record.result = "tool_error"
                    record.error = f"{type(error).__name__}: {error}"[:300]
                    log.warning("Saving failed: %s", record.error)
                    return Reply(COULDNT_SAVE)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, default=str, ensure_ascii=False),
                    }
                )
                if ctx.saved is not None:
                    self.pending.pop(chat_id, None)
                    record.result = "saved"
                    return Reply(saved_text(ctx.saved))
                if ctx.duplicate is not None and ctx.receipt is not None and not ctx.problems:
                    # A good receipt that's already saved: the code asks, the same way every time.
                    self.pending[chat_id] = Pending(messages, ctx.receipt, "duplicate")
                    record.result = "duplicate"
                    return Reply(duplicate_question(ctx.duplicate[1]), SAVE_ANYWAY_SKIP)

    def _text_reply(
        self,
        chat_id: int,
        messages: list[dict[str, Any]],
        ctx: ToolContext,
        reply: ModelReply,
        record: RunRecord,
    ) -> Reply:
        """The model answered in words instead of calling a tool."""
        text = (reply.text or "").strip()
        if not text:
            self.pending.pop(chat_id, None)
            record.result = "no_answer"
            return Reply(COULDNT_FINISH)
        if text.lower().replace("’", "'").startswith(FINAL_REPLIES):
            self.pending.pop(chat_id, None)
            record.result = "not_a_receipt"
            return Reply(text)
        # Anything else is a question: keep the receipt until the user answers.
        self.pending[chat_id] = Pending(messages, ctx.receipt, "answer")
        record.result = "question"
        return Reply(text, YES_EDIT if is_yes_no_question(text) else [])

    def _save_anyway(self, chat_id: int, pending: Pending, record: RunRecord) -> Reply:
        """The user pressed Save anyway on the duplicate warning: save the checked fields."""
        ctx = self._context(chat_id, user_confirmed=True)
        ctx.save_anyway = True
        record.tools.append("save_expense")
        if pending.receipt is None:
            self.pending.pop(chat_id, None)
            record.result = "not_saved"
            return Reply(COULDNT_FINISH)
        try:
            run_tool("save_expense", receipt_fields(pending.receipt), ctx)
        except OSError as error:
            record.result = "tool_error"
            record.error = f"{type(error).__name__}: {error}"[:300]
            return Reply(COULDNT_SAVE)
        self.pending.pop(chat_id, None)
        if ctx.saved is None:
            record.result = "not_saved"
            return Reply(COULDNT_FINISH)
        record.result = "saved"
        return Reply(saved_text(ctx.saved))

    def _context(self, chat_id: int, user_confirmed: bool = False) -> ToolContext:
        return ToolContext(
            chat_id=chat_id, store=self.store, now=self.clock(), user_confirmed=user_confirmed
        )


def saved_text(receipt: Receipt) -> str:
    return f"Saved: {receipt.merchant}, {receipt.total:.2f} {receipt.currency}, {receipt.category}"


def duplicate_question(row: dict[str, str]) -> str:
    day = date.fromisoformat(row["Date"])
    return (
        f"You already saved this one ({row['Merchant']}, {row['Total']} {row['Currency']}, "
        f"{MONTHS[day.month - 1]} {day.day}). Save it again?"
    )


def is_yes_no_question(text: str) -> bool:
    words = text.split()
    return bool(words) and text.rstrip().endswith("?") and words[0].lower() in YES_NO_STARTS


def receipt_fields(receipt: Receipt) -> dict[str, Any]:
    """A checked Receipt as the six text fields the tools take."""
    return {
        "date": receipt.date.isoformat() if receipt.date else None,
        "merchant": receipt.merchant,
        "total": f"{receipt.total:.2f}" if receipt.total is not None else None,
        "tax": f"{receipt.tax:.2f}" if receipt.tax is not None else None,
        "currency": receipt.currency,
        "category": receipt.category,
    }
