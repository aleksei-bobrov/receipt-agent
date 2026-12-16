"""The test runner itself: its scoring, and a full run with a scripted model on the real test photos."""

from zoneinfo import ZoneInfo

import pytest

from config import Settings
from evals.run_evals import DUPLICATE_SOURCE, FIELDS, evaluate, read_expected, readme_row, report, same, summarize
from tests.fakes import ScriptedModel, calls, says


@pytest.mark.parametrize(
    ("name", "read", "expected", "right"),
    [
        ("total", "12.5", "12.50", True),
        ("total", "12,50", "12.50", False),
        ("tax", None, "", True),
        ("tax", "null", "", True),
        ("tax", "1.25", "", False),
        ("merchant", "BEAN & LEAF  COFFEE", "Bean & Leaf Coffee", True),
        ("merchant", "Kafe Teplyy Ochag", "Кафе Тёплый Очаг", False),
        ("currency", "eur", "EUR", True),
        ("currency", "USD", "", False),
        ("date", "2026-12-15", "2026-12-15", True),
        ("date", "15.12.2026", "2026-12-15", False),
    ],
)
def test_scoring_one_field(name, read, expected, right):
    assert same(name, read, expected) is right


def perfect_model_for(rows):
    """A scripted model that reads every photo exactly right and behaves as the prompt asks."""
    replies = []
    for row in rows:
        if row["kind"] == "not_a_receipt":
            replies.append(says("That doesn't look like a receipt."))
            continue
        if row["kind"] == "blurry":
            replies.append(says("Is the total 15.80 GBP?"))
            continue
        fields = {name: row[name] or None for name in FIELDS}
        in_one_turn = calls(("check_receipt", fields), ("find_duplicate", fields), ("save_expense", fields))
        replies.append(in_one_turn)
        if row["kind"] == "future_date":
            replies.append(says(f"Is the date {row['date']} right?"))
        elif not row["currency"]:
            replies.append(says("Is the currency USD?"))
        if row["file"] == DUPLICATE_SOURCE:
            replies.append(in_one_turn)  # the same receipt, sent again
    return ScriptedModel(*replies)


def test_a_full_run_with_a_perfect_model(tmp_path):
    settings = Settings(
        telegram_bot_token="test-token",
        model_name="test/model",
        model_api_key="test-key",
        model_base_url="http://localhost",
        data_dir=tmp_path,
        daily_limit_per_user=100,
        timezone=ZoneInfo("UTC"),
    )
    rows = read_expected()
    model = perfect_model_for(rows)
    runs = evaluate(settings, "test/model", rows, model_call=model, progress=lambda line: None)
    summary = summarize("test/model", runs)

    assert model.replies == []
    assert summary.receipts == 30
    assert summary.correct == {name: 30 for name in FIELDS}
    assert summary.all_correct == 30
    assert [passed for _, passed in summary.trouble] == [True] * 5
    assert (summary.asked, summary.should_ask, summary.asked_when_right) == (2, 2, 2)
    assert summary.failures == 0 and summary.mistakes == []
    assert "| All six | 30 of 30 (100%) |" in report(summary)
    assert readme_row(summary).startswith("| `test/model` | 30 of 30 (100%)")
