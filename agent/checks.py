"""The checks: plain code that decides whether what the model read makes sense.

The model reads the photo; this code checks what it read, the same way every
time. A receipt with a problem is never saved. The one problem a user can
wave through is a date in the future, because only they can say whether the
date on the paper is right. Missing or broken values always have to be fixed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from agent.receipt import CATEGORIES

DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
AMOUNT_PATTERN = re.compile(r"-?\d+(\.\d{1,2})?")
CURRENCY_PATTERN = re.compile(r"[A-Z]{3}")
MISSING_WORDS = {"", "-", "null", "none", "n/a", "na", "unknown"}  # ways models write "nothing"
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Problem:
    message: str  # short, for the model and the log
    can_confirm: bool = False  # True when the user may confirm the value as it is


@dataclass(frozen=True)
class Receipt:
    """The six fields after checking, as proper types. None where a field is missing or broken."""

    date: date | None
    merchant: str | None
    total: Decimal | None
    tax: Decimal | None
    currency: str | None
    category: str | None


def check_receipt(fields: dict[str, Any], today: date) -> tuple[Receipt, list[Problem]]:
    """Turn the model's fields into a Receipt and list every problem, most important first.

    `today` is passed in, in the bot's time zone, so the tests can choose it.
    """
    problems: list[Problem] = []

    total = _amount("total", fields.get("total"), problems)
    if total is not None and total <= 0:
        problems.append(Problem("total must be above 0"))

    day = _date(fields.get("date"), today, problems)

    currency = _text(fields.get("currency"))
    if currency is None:
        problems.append(Problem("currency is missing"))
    else:
        currency = currency.upper()
        if not CURRENCY_PATTERN.fullmatch(currency):
            problems.append(Problem(f'currency "{currency}" isn\'t a 3-letter code like EUR'))

    merchant = _text(fields.get("merchant"))
    if merchant is None:
        problems.append(Problem("merchant is missing"))

    tax = _amount("tax", fields.get("tax"), problems, required=False)
    if tax is not None:
        if tax < 0:
            problems.append(Problem("tax can't be negative"))
        elif total is not None and tax >= total:
            problems.append(Problem("tax must be smaller than the total"))

    category = _category(fields.get("category"), problems)
    return Receipt(day, merchant, total, tax, currency, category), problems


def blocking(problems: list[Problem], user_confirmed: bool) -> list[Problem]:
    """The problems that still stop a save. Once the user has answered, they can confirm some."""
    return [problem for problem in problems if not (user_confirmed and problem.can_confirm)]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in MISSING_WORDS else text


def _amount(name: str, value: Any, problems: list[Problem], required: bool = True) -> Decimal | None:
    text = _text(value)
    if text is None:
        if required:
            problems.append(Problem(f"{name} is missing"))
        return None
    if not AMOUNT_PATTERN.fullmatch(text):
        problems.append(Problem(f'{name} "{text}" isn\'t an amount like 12.50'))
        return None
    return Decimal(text).quantize(CENT)


def _date(value: Any, today: date, problems: list[Problem]) -> date | None:
    text = _text(value)
    if text is None:
        problems.append(Problem("date is missing"))
        return None
    if not DATE_PATTERN.fullmatch(text):
        problems.append(Problem(f'date "{text}" isn\'t written as YYYY-MM-DD'))
        return None
    try:
        day = date.fromisoformat(text)
    except ValueError:
        problems.append(Problem(f"date {text} doesn't exist"))
        return None
    if day > today:
        problems.append(Problem(f"date {text} is in the future", can_confirm=True))
    return day


def _category(value: Any, problems: list[Problem]) -> str | None:
    text = _text(value)
    if text is None:
        problems.append(Problem("category is missing"))
        return None
    for name in CATEGORIES:
        if name.lower() == text.lower():
            return name
    problems.append(Problem(f'category "{text}" isn\'t one of: {", ".join(CATEGORIES)}'))
    return None
