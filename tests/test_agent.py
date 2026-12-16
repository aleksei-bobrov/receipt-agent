"""The agent, with a scripted model instead of a real one.

Each test lists what the "model" will answer, in order, and checks what the
agent does with it: the user stories from the requirements, and the limits.
Nothing is sent to OpenRouter, so these tests are free and take a second.
"""

import io
import json
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from agent.agent import (
    COULDNT_FINISH,
    COULDNT_READ,
    COULDNT_SAVE,
    SAVE_ANYWAY_SKIP,
    SEND_A_PHOTO,
    YES_EDIT,
    Agent,
    Reply,
)
from agent.llm import ModelReply, ToolCall
from config import Settings
from storage.expenses import ExpenseStore

NOW = datetime(2026, 12, 16, 10, 42, tzinfo=ZoneInfo("UTC"))
GOOD = {
    "date": "2026-12-15",
    "merchant": "Coffee House",
    "total": "12.50",
    "tax": "1.25",
    "currency": "EUR",
    "category": "Food",
}
BLURRY = {**GOOD, "total": None}
FUTURE = {**GOOD, "date": "2031-05-14"}


class ScriptError(BaseException):
    """Not an Exception, so the agent's own error handling can't hide it."""


class ScriptedModel:
    """Stands in for the model: returns the scripted replies in order, and remembers what it saw."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def __call__(self, settings, messages, tools=None, model=None):
        self.seen.append(list(messages))
        if not self.replies:
            raise ScriptError("the model was called more often than the test expected")
        return self.replies.pop(0)


def calls(*tool_calls):
    """A model reply that calls tools: calls(("check_receipt", fields), ...)."""
    made = [
        ToolCall(id=f"call_{n}", name=name, arguments=args, raw_arguments=json.dumps(args))
        for n, (name, args) in enumerate(tool_calls)
    ]
    message = {
        "role": "assistant",
        "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.raw_arguments}}
            for c in made
        ],
    }
    return ModelReply(None, made, 1000, 50, Decimal("0.0004"), 0.1, message)


def says(text):
    """A model reply in words, without tool calls."""
    return ModelReply(text, [], 1000, 20, Decimal("0.0003"), 0.1, {"role": "assistant", "content": text})


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 500), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


@pytest.fixture
def make_agent(tmp_path):
    def make(*replies, limit=20, store=None, model_call=None):
        settings = Settings(
            telegram_bot_token="test-token",
            model_name="test/model",
            model_api_key="test-key",
            model_base_url="http://localhost",
            data_dir=tmp_path / "data",
            daily_limit_per_user=limit,
            timezone=ZoneInfo("UTC"),
        )
        model = ScriptedModel(*replies)
        agent = Agent(
            settings,
            store=store,
            model_call=model_call or model,
            clock=lambda: NOW,
            log_file=tmp_path / "runs.jsonl",
        )
        return agent, model

    return make


# Story 1: a clear receipt is saved.
def test_a_clear_receipt_is_saved(make_agent):
    agent, model = make_agent(
        calls(("check_receipt", GOOD)),
        calls(("find_duplicate", GOOD)),
        calls(("save_expense", GOOD)),
    )
    reply = agent.handle_message(1, image=photo())
    assert reply == Reply("Saved: Coffee House, 12.50 EUR, Food")
    rows = agent.store.rows(1)
    assert len(rows) == 1
    assert rows[0]["Confirmed by user"] == "No"
    assert rows[0]["Saved at"] == "2026-12-16 10:42"
    assert model.replies == []  # the code wrote the reply after saving, without a 4th model call


# Story 2: an unclear receipt makes the bot ask before saving.
def test_an_unclear_receipt_is_saved_after_the_user_says_yes(make_agent):
    agent, model = make_agent(
        calls(("check_receipt", BLURRY)),
        calls(("check_receipt", BLURRY)),  # looks at the photo once more
        says("Is the total 12.50 EUR?"),
        calls(("save_expense", GOOD)),
    )
    reply = agent.handle_message(1, image=photo())
    assert reply == Reply("Is the total 12.50 EUR?", YES_EDIT)
    assert agent.store.rows(1) == []

    reply = agent.handle_message(1, text="Yes")
    assert reply == Reply("Saved: Coffee House, 12.50 EUR, Food")
    assert agent.store.rows(1)[0]["Confirmed by user"] == "Yes"
    conversation = model.seen[-1]  # the unfinished receipt went back with the answer
    assert conversation[1]["content"][0]["type"] == "image_url"
    assert conversation[-1] == {"role": "user", "content": "Yes"}


def test_edit_asks_for_the_value_without_calling_the_model(make_agent):
    agent, model = make_agent(
        calls(("check_receipt", BLURRY)),
        says("Is the total 12.50 EUR?"),
        calls(("save_expense", {**GOOD, "total": "21.50"})),
    )
    agent.handle_message(1, image=photo())
    assert agent.handle_message(1, text="Edit") == Reply("Type the right value.")
    assert len(model.seen) == 2

    reply = agent.handle_message(1, text="21.50")
    assert reply == Reply("Saved: Coffee House, 21.50 EUR, Food")
    assert model.seen[-1][-1] == {"role": "user", "content": "No. The right value is: 21.50"}


def test_a_question_that_isnt_yes_or_no_has_no_buttons(make_agent):
    agent, _ = make_agent(calls(("check_receipt", BLURRY)), says("I can't read the total. What is it?"))
    assert agent.handle_message(1, image=photo()) == Reply("I can't read the total. What is it?")


# Story 3: a receipt that's already saved.
def test_a_duplicate_is_saved_only_after_save_anyway(make_agent):
    first_time = [calls(("check_receipt", GOOD)), calls(("find_duplicate", GOOD)), calls(("save_expense", GOOD))]
    again = [calls(("check_receipt", GOOD)), calls(("find_duplicate", GOOD))]
    agent, model = make_agent(*first_time, *again, *again)
    agent.handle_message(1, image=photo())

    reply = agent.handle_message(1, image=photo())
    assert reply == Reply(
        "You already saved this one (Coffee House, 12.50 EUR, Dec 15). Save it again?",
        SAVE_ANYWAY_SKIP,
    )
    assert agent.handle_message(1, text="Skip") == Reply("Skipped. Nothing was saved.")
    assert len(agent.store.rows(1)) == 1

    agent.handle_message(1, image=photo())
    assert agent.handle_message(1, text="Save anyway") == Reply("Saved: Coffee House, 12.50 EUR, Food")
    rows = agent.store.rows(1)
    assert len(rows) == 2
    assert rows[1]["Confirmed by user"] == "Yes"
    assert model.replies == []


def test_the_model_cant_skip_the_duplicate_check(make_agent):
    agent, _ = make_agent(calls(("save_expense", GOOD)), calls(("save_expense", GOOD)))
    agent.handle_message(1, image=photo())
    reply = agent.handle_message(1, image=photo())  # straight to save_expense again
    assert reply.buttons == SAVE_ANYWAY_SKIP
    assert len(agent.store.rows(1)) == 1


def test_the_model_cant_save_a_receipt_with_problems_or_claim_a_confirmation(make_agent):
    agent, _ = make_agent(
        calls(("save_expense", {**BLURRY, "confirmed_by_user": True})),
        says("I can't read the total. What is it?"),
    )
    agent.handle_message(1, image=photo())
    assert agent.store.rows(1) == []


# Story 4: a photo that isn't a receipt.
def test_a_photo_that_isnt_a_receipt(make_agent):
    agent, _ = make_agent(says("That doesn't look like a receipt."))
    assert agent.handle_message(1, image=photo()) == Reply("That doesn't look like a receipt.")
    assert agent.handle_message(1, text="Yes") == Reply(SEND_A_PHOTO)  # nothing is waiting


# Trouble case: a date in the future.
def test_a_future_date_is_saved_only_after_the_user_confirms_it(make_agent):
    agent, _ = make_agent(
        calls(("save_expense", FUTURE)),
        says("Is the date 2031-05-14 right?"),
        calls(("save_expense", FUTURE)),
    )
    reply = agent.handle_message(1, image=photo())
    assert reply == Reply("Is the date 2031-05-14 right?", YES_EDIT)
    assert agent.store.rows(1) == []
    assert agent.handle_message(1, text="Yes").text.startswith("Saved:")
    assert agent.store.rows(1)[0]["Date"] == "2031-05-14"


# Limits and errors.
def test_the_agent_stops_after_six_tool_calls(make_agent):
    agent, model = make_agent(*[calls(("check_receipt", BLURRY)) for _ in range(7)])
    assert agent.handle_message(1, image=photo()) == Reply(COULDNT_FINISH)
    assert agent.store.rows(1) == []
    assert model.replies == []


def test_a_storage_failure_saves_nothing(make_agent, tmp_path):
    class BrokenStore(ExpenseStore):
        def add(self, *args, **kwargs):
            raise OSError("disk full")

    agent, _ = make_agent(calls(("save_expense", GOOD)), store=BrokenStore(tmp_path / "data"))
    assert agent.handle_message(1, image=photo()) == Reply(COULDNT_SAVE)
    assert agent.store.rows(1) == []


def test_a_model_error_gets_a_short_reply(make_agent):
    def broken_model(*args, **kwargs):
        raise RuntimeError("connection refused")

    agent, _ = make_agent(model_call=broken_model)
    assert agent.handle_message(1, image=photo()) == Reply(COULDNT_READ)


def test_a_file_that_isnt_an_image(make_agent):
    agent, model = make_agent()
    assert agent.handle_message(1, image=b"%PDF-1.7 not a photo") == Reply(SEND_A_PHOTO)
    assert model.seen == []


def test_a_new_photo_replaces_the_unfinished_receipt(make_agent):
    agent, _ = make_agent(
        calls(("check_receipt", BLURRY)),
        says("Is the total 12.50 EUR?"),
        says("That doesn't look like a receipt."),
    )
    agent.handle_message(1, image=photo())
    agent.handle_message(1, image=photo())
    assert agent.handle_message(1, text="Yes") == Reply(SEND_A_PHOTO)


def test_the_daily_limit_counts_each_user_separately(make_agent):
    not_a_receipt = "That doesn't look like a receipt."
    agent, model = make_agent(says(not_a_receipt), says(not_a_receipt), limit=1)
    agent.handle_message(1, image=photo())
    reply = agent.handle_message(1, image=photo())
    assert reply.text == "You've reached today's limit of 1 receipt. Please try again tomorrow."
    assert agent.handle_message(2, image=photo()).text == not_a_receipt  # another user isn't affected
    assert len(model.seen) == 2


def test_each_message_gets_one_log_line_without_photo_or_text(make_agent, tmp_path):
    agent, _ = make_agent(
        calls(("check_receipt", GOOD)),
        calls(("find_duplicate", GOOD)),
        calls(("save_expense", GOOD)),
    )
    agent.handle_message(1, image=photo())
    lines = (tmp_path / "runs.jsonl").read_text().splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert line["result"] == "saved"
    assert line["tools"] == ["check_receipt", "find_duplicate", "save_expense"]
    assert line["model_calls"] == 3
    assert line["input_tokens"] == 3000
    assert line["cost_usd"] == "0.0012"
    assert "Coffee" not in lines[0] and "base64" not in lines[0]
