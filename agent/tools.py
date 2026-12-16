"""The three tools the model can call, and the code behind them.

    check_receipt   checks the six fields (see agent/checks.py)
    find_duplicate  looks for the same receipt among the chat's saved ones
    save_expense    checks again, looks for duplicates again, then saves

The model only decides when to call them. What they allow is decided here:
save_expense refuses a receipt with problems unless the user confirmed it,
and refuses a duplicate unless the user pressed Save anyway. Both facts come
from the bot, which saw the user's answer. The model can't claim them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from agent.checks import Problem, Receipt, blocking, check_receipt
from agent.receipt import RECEIPT_FIELDS_SCHEMA
from storage.expenses import ExpenseStore

CHECK_RECEIPT_TOOL = {
    "type": "function",
    "function": {
        "name": "check_receipt",
        "description": (
            "Check the fields read from a receipt photo. Returns ok, or a list of problems "
            "such as a missing total or a date in the future."
        ),
        "parameters": RECEIPT_FIELDS_SCHEMA,
    },
}

FIND_DUPLICATE_TOOL = {
    "type": "function",
    "function": {
        "name": "find_duplicate",
        "description": (
            "Look for the same receipt among the ones this user already saved: "
            "the same merchant, date and total."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                name: RECEIPT_FIELDS_SCHEMA["properties"][name]
                for name in ("merchant", "date", "total")
            },
            "required": ["merchant", "date", "total"],
            "additionalProperties": False,
        },
    },
}

SAVE_EXPENSE_TOOL = {
    "type": "function",
    "function": {
        "name": "save_expense",
        "description": (
            "Save the receipt as a row in the user's expenses. It checks the fields again "
            "and refuses problems the user hasn't confirmed, and receipts already saved."
        ),
        "parameters": RECEIPT_FIELDS_SCHEMA,
    },
}

TOOL_DEFINITIONS = [CHECK_RECEIPT_TOOL, FIND_DUPLICATE_TOOL, SAVE_EXPENSE_TOOL]


@dataclass
class ToolContext:
    """What the tools know about the current message, and what they found out."""

    chat_id: int
    store: ExpenseStore
    now: datetime  # in the bot's time zone
    user_confirmed: bool = False  # set by the bot: the user answered a question about this receipt
    save_anyway: bool = False  # set by the bot: the user pressed Save anyway
    receipt: Receipt | None = None  # the fields from the last check or save
    problems: list[Problem] = field(default_factory=list)  # problems that still block a save
    duplicate: tuple[int, dict[str, str]] | None = None  # (row number, row) of a saved match
    saved: Receipt | None = None  # set once save_expense has written the row

    @property
    def today(self) -> date:
        return self.now.date()


def run_tool(name: str, arguments: dict[str, Any] | None, ctx: ToolContext) -> dict[str, Any]:
    """Run one tool call and return the result that goes back to the model.

    Raises OSError if the expense file can't be read or written.
    """
    if arguments is None:
        return {"error": "The arguments weren't valid JSON. Call the tool again."}
    if name == "check_receipt":
        return _check(arguments, ctx)
    if name == "find_duplicate":
        return _find_duplicate(arguments, ctx)
    if name == "save_expense":
        return _save(arguments, ctx)
    return {"error": f"There's no tool called {name}."}


def _check(arguments: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    receipt, problems = check_receipt(arguments, ctx.today)
    ctx.receipt = receipt
    ctx.problems = blocking(problems, ctx.user_confirmed)
    return {"ok": not ctx.problems, "problems": [problem.message for problem in ctx.problems]}


def _find_duplicate(arguments: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    receipt, _ = check_receipt(arguments, ctx.today)
    if receipt.merchant is None or receipt.date is None or receipt.total is None:
        return {"duplicate": False, "note": "A valid merchant, date and total are needed to look."}
    matches = ctx.store.find_matches(ctx.chat_id, receipt.merchant, receipt.date, receipt.total)
    if not matches:
        return {"duplicate": False}
    ctx.duplicate = matches[-1]
    number, row = ctx.duplicate
    return {"duplicate": True, "row": number, "saved_row": row}


def _save(arguments: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    receipt, problems = check_receipt(arguments, ctx.today)
    ctx.receipt = receipt
    ctx.problems = blocking(problems, ctx.user_confirmed)
    if ctx.problems:
        return {
            "saved": False,
            "problems": [problem.message for problem in ctx.problems],
            "next": "Ask the user one short question about the first problem.",
        }

    # No problems means every required field is there and valid.
    assert receipt.date and receipt.merchant and receipt.total and receipt.currency and receipt.category
    matches = ctx.store.find_matches(ctx.chat_id, receipt.merchant, receipt.date, receipt.total)
    if matches and not ctx.save_anyway:
        ctx.duplicate = matches[-1]
        return {"saved": False, "duplicate": True, "row": matches[-1][0]}

    ctx.store.add(
        ctx.chat_id,
        day=receipt.date,
        merchant=receipt.merchant,
        total=receipt.total,
        tax=receipt.tax,
        currency=receipt.currency,
        category=receipt.category,
        confirmed_by_user=ctx.user_confirmed,
        saved_at=ctx.now,
    )
    ctx.saved = receipt
    return {"saved": True}
