"""The test runner itself: its scoring, a full run with a scripted model on the real test photos,
and continuing after a run was cut short."""

from zoneinfo import ZoneInfo

import pytest

from config import Settings
from evals.run_evals import (
    DUPLICATE_SOURCE,
    FIELDS,
    append_progress,
    evaluate,
    load_progress,
    read_expected,
    readme_row,
    report,
    same,
    summarize,
    units,
)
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


class DailyLimit:
    """Passes a number of calls to the model, then fails like a used-up daily limit."""

    def __init__(self, model, calls_allowed):
        self.model = model
        self.calls_left = calls_allowed

    def __call__(self, *args, **kwargs):
        if self.calls_left == 0:
            raise RuntimeError("Error code: 429 - Rate limit exceeded: free-models-per-day")
        self.calls_left -= 1
        return self.model(*args, **kwargs)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        telegram_bot_token="test-token",
        model_name="test/model",
        model_api_key="test-key",
        model_base_url="http://localhost",
        data_dir=tmp_path,
        daily_limit_per_user=100,
        timezone=ZoneInfo("UTC"),
    )


def quiet(line):
    pass


def assert_perfect(summary):
    assert summary.receipts == 30
    assert summary.correct == {name: 30 for name in FIELDS}
    assert summary.all_correct == 30
    assert [passed for _, passed in summary.trouble] == [True] * 5
    assert (summary.asked, summary.should_ask, summary.asked_when_right) == (2, 2, 2)
    assert summary.mistakes == []


def test_a_full_run_with_a_perfect_model(settings):
    rows = read_expected()
    model = perfect_model_for(rows)
    runs, stopped = evaluate(settings, "test/model", rows, model_call=model, progress=quiet)
    summary = summarize("test/model", runs)

    assert not stopped
    assert model.replies == []
    assert_perfect(summary)
    assert "| All six | 30 of 30 (100%) |" in report(summary)
    assert readme_row(summary).startswith("| `test/model` | 30 of 30 (100%)")


def test_a_run_cut_short_continues_where_it_stopped(settings, tmp_path):
    rows = read_expected()
    model = perfect_model_for(rows)
    progress = tmp_path / "progress.jsonl"
    save = lambda run: append_progress(progress, run)  # noqa: E731

    # The first run gets 10 model calls, then the "daily limit" hits.
    first, stopped = evaluate(settings, "test/model", rows, save=save, model_call=DailyLimit(model, 10), progress=quiet)
    assert stopped
    done = load_progress(progress)
    assert 0 < len(done) < len(units(rows))
    assert all(not run.failed for run in done.values())  # failed photos are retried, not saved

    # The next run skips the finished photos and does the rest.
    rest, stopped = evaluate(settings, "test/model", rows, done=done, save=save, model_call=model, progress=quiet)
    assert not stopped
    assert model.replies == []  # no finished photo was sent again
    assert set(load_progress(progress)) == set(units(rows))
    assert_perfect(summarize("test/model", list(load_progress(progress).values())))
