"""The checks on the six fields. No model and no files: these run in a fraction of a second."""

from datetime import date
from decimal import Decimal

import pytest

from agent.checks import blocking, check_receipt

TODAY = date(2026, 12, 16)
GOOD = {
    "date": "2026-12-15",
    "merchant": "Coffee House",
    "total": "12.50",
    "tax": "1.25",
    "currency": "EUR",
    "category": "Food",
}


def problems(fields):
    return [problem.message for problem in check_receipt(fields, TODAY)[1]]


def test_a_good_receipt_has_no_problems():
    receipt, found = check_receipt(GOOD, TODAY)
    assert found == []
    assert receipt.date == date(2026, 12, 15)
    assert receipt.total == Decimal("12.50")
    assert receipt.tax == Decimal("1.25")


@pytest.mark.parametrize("name", ["date", "merchant", "total", "currency", "category"])
def test_required_fields_must_be_there(name):
    assert f"{name} is missing" in problems({**GOOD, name: None})


def test_tax_may_be_missing():
    receipt, found = check_receipt({**GOOD, "tax": None}, TODAY)
    assert found == []
    assert receipt.tax is None


@pytest.mark.parametrize("value", ["", "null", "N/A", "unknown", "  "])
def test_words_for_nothing_count_as_missing(value):
    assert "total is missing" in problems({**GOOD, "total": value})


def test_date_must_be_written_as_yyyy_mm_dd():
    assert problems({**GOOD, "date": "15.12.2026"}) == ['date "15.12.2026" isn\'t written as YYYY-MM-DD']


def test_date_must_exist():
    assert problems({**GOOD, "date": "2026-02-30"}) == ["date 2026-02-30 doesn't exist"]


def test_a_future_date_is_a_problem_the_user_can_confirm():
    _, found = check_receipt({**GOOD, "date": "2031-05-14"}, TODAY)
    assert [problem.message for problem in found] == ["date 2031-05-14 is in the future"]
    assert blocking(found, user_confirmed=False) == found
    assert blocking(found, user_confirmed=True) == []


def test_missing_values_still_block_after_the_user_answered():
    _, found = check_receipt({**GOOD, "total": None}, TODAY)
    assert blocking(found, user_confirmed=True) == found


def test_today_is_not_in_the_future():
    assert problems({**GOOD, "date": "2026-12-16"}) == []


def test_total_must_be_above_zero():
    assert problems({**GOOD, "total": "0.00", "tax": None}) == ["total must be above 0"]


@pytest.mark.parametrize("text", ["12,50", "12.505", "EUR 12.50", "twelve"])
def test_amounts_must_look_like_12_50(text):
    assert problems({**GOOD, "total": text, "tax": None}) == [f'total "{text}" isn\'t an amount like 12.50']


def test_amounts_become_two_decimals():
    receipt, _ = check_receipt({**GOOD, "total": "1234.5", "tax": 7}, TODAY)
    assert receipt.total == Decimal("1234.50")
    assert receipt.tax == Decimal("7.00")


def test_tax_must_be_smaller_than_the_total():
    assert problems({**GOOD, "tax": "12.50"}) == ["tax must be smaller than the total"]
    assert problems({**GOOD, "tax": "-1.00"}) == ["tax can't be negative"]


def test_currency_is_a_three_letter_code():
    assert check_receipt({**GOOD, "currency": "eur"}, TODAY)[0].currency == "EUR"
    assert problems({**GOOD, "currency": "EURO"}) == ['currency "EURO" isn\'t a 3-letter code like EUR']


def test_category_comes_from_the_list():
    assert check_receipt({**GOOD, "category": "food"}, TODAY)[0].category == "Food"
    assert problems({**GOOD, "category": "Groceries"})[0].startswith('category "Groceries" isn\'t one of')


def test_the_most_important_problem_comes_first():
    found = problems({name: None for name in GOOD})
    assert found[0] == "total is missing"
    assert found[1] == "date is missing"
