"""Step 4: test the agent on the test receipts and score one model.

Run it from the project folder, with the virtual environment active:

    python -m evals.run_evals                              # the model in MODEL_NAME
    python -m evals.run_evals --model provider/model-name
    python -m evals.run_evals --limit 5                    # the first 5 photos only

Every photo goes through the real agent, as if someone had sent it to the bot,
but the receipts are saved in a temporary folder, not in data/. The script
compares what the model read with evals/expected.csv, checks the trouble
cases, and reports accuracy, speed and cost. A full run saves the results in
evals/results/, ready for the README.

Each photo is one or more requests to the model: a full run (35 photos plus
the duplicate check) sends about 40 to 100 requests.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
from typing import Any

from agent.agent import Agent
from agent.llm import ModelReply, call_model
from config import Settings, SettingsError, load_settings
from storage.expenses import ExpenseStore

EVALS_DIR = Path(__file__).resolve().parent
RECEIPTS_DIR = EVALS_DIR / "receipts"
EXPECTED_FILE = EVALS_DIR / "expected.csv"
RESULTS_DIR = EVALS_DIR / "results"
FIELDS = ["date", "merchant", "total", "tax", "currency", "category"]
NOTHING = {"", "-", "null", "none", "n/a", "na", "unknown"}
FAILED = {"model_error", "tool_error", "error", "too_many_tool_calls", "no_answer"}
DUPLICATE_SOURCE = "receipt_01.jpg"  # sent a second time to test the duplicate warning
STOP_AFTER_FAILURES = 3
TROUBLE_CASES = [
    ("blurry", "Blurry photo: asks before saving"),
    ("duplicate", "Same receipt twice: warns before saving it again"),
    ("not_a_receipt", "Photo that isn't a receipt: says so, saves nothing"),
    ("no_tax", "Receipt with no tax: saves it with tax empty"),
    ("future_date", "Date in the future: asks before saving"),
]


class TooManyFailures(Exception):
    """Several photos in a row failed, so the rest would probably fail too."""


class FirstRead:
    """Passes model calls through, and keeps the first fields the model sent to a tool."""

    def __init__(self, model_call: Callable[..., ModelReply]) -> None:
        self.model_call = model_call
        self.fields: dict[str, Any] | None = None

    def __call__(self, settings: Settings, messages: list, tools=None, model=None) -> ModelReply:
        reply = self.model_call(settings, messages, tools=tools, model=model)
        if self.fields is None:
            for call in reply.tool_calls:
                if call.name in ("check_receipt", "save_expense") and call.arguments is not None:
                    self.fields = call.arguments
                    break
        return reply


@dataclass
class PhotoRun:
    file: str
    kind: str
    expected: dict[str, str]
    result: str  # what the agent did, from its run log: saved, question, duplicate...
    reply: str
    read: dict[str, Any] | None  # the model's first reading of the six fields
    seconds: float
    cost: Decimal | None
    model_calls: int
    saved: list[dict[str, str]]  # the rows in this photo's expense file afterwards
    correct: dict[str, bool] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.result in FAILED

    def passed(self) -> bool | None:
        """For a trouble case, whether the agent did the right thing. None for other photos."""
        if self.kind in ("blurry", "future_date"):
            return self.result == "question" and not self.saved
        if self.kind == "not_a_receipt":
            return self.result == "not_a_receipt" and not self.saved
        if self.kind == "no_tax":
            return self.result == "saved" and self.saved[-1]["Tax"] == ""
        if self.kind == "duplicate":
            return self.result == "duplicate" and len(self.saved) == 1
        return None


@dataclass
class Summary:
    model: str
    receipts: int
    correct: dict[str, int]
    all_correct: int
    asked: int
    should_ask: int  # receipts that show only "$", where asking about the currency is right
    asked_when_right: int
    trouble: list[tuple[str, bool | None]]  # (what should happen, passed, or None if not run)
    average_seconds: float
    slowest_seconds: float
    average_cost: Decimal | None
    total_cost: Decimal | None
    average_calls: float
    failures: int
    mistakes: list[str]


def read_expected() -> list[dict[str, str]]:
    with EXPECTED_FILE.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def plain(value: Any) -> str:
    text = "" if value is None else " ".join(str(value).split())
    return "" if text.lower() in NOTHING else text


def same(name: str, read: Any, expected: str) -> bool:
    """Whether the model read one field right. Empty means "not on the receipt" on both sides."""
    got, want = plain(read), plain(expected)
    if name in ("total", "tax") and got and want:
        try:
            return Decimal(got) == Decimal(want)
        except InvalidOperation:
            return False
    return got.casefold() == want.casefold()


def send(agent: Agent, reader: FirstRead, row: dict[str, str], photo: bytes, kind: str) -> PhotoRun:
    """Send one photo to the agent, as a user would, and record what happened."""
    reader.fields = None
    reply = agent.handle_message(1, image=photo)
    log = json.loads(agent.log_file.read_text(encoding="utf-8").splitlines()[-1])
    run = PhotoRun(
        file=row["file"],
        kind=kind,
        expected=row,
        result=log["result"],
        reply=reply.text,
        read=reader.fields,
        seconds=log["seconds"],
        cost=Decimal(log["cost_usd"]) if log["cost_usd"] is not None else None,
        model_calls=log["model_calls"],
        saved=agent.store.rows(1),
    )
    if kind in ("receipt", "no_tax", "future_date"):
        run.correct = {name: same(name, (reader.fields or {}).get(name), row[name]) for name in FIELDS}
    return run


def evaluate(
    settings: Settings,
    model: str,
    rows: list[dict[str, str]],
    model_call: Callable[..., ModelReply] = call_model,
    progress: Callable[[str], None] = print,
) -> list[PhotoRun]:
    """Send every photo to a fresh agent with an empty expense file, and collect the runs."""
    runs: list[PhotoRun] = []
    failures_in_a_row = 0
    with tempfile.TemporaryDirectory() as temp:
        for number, row in enumerate(rows):
            folder = Path(temp) / f"photo_{number}"
            reader = FirstRead(model_call)
            agent = Agent(
                settings,
                store=ExpenseStore(folder),
                model_call=reader,
                model=model,
                log_file=folder / "runs.jsonl",
            )
            photo = (RECEIPTS_DIR / row["file"]).read_bytes()
            sent = [send(agent, reader, row, photo, row["kind"])]
            if row["file"] == DUPLICATE_SOURCE and sent[0].result == "saved":
                sent.append(send(agent, reader, row, photo, "duplicate"))
            for run in sent:
                runs.append(run)
                progress(describe(run))
                failures_in_a_row = failures_in_a_row + 1 if run.failed else 0
            if failures_in_a_row >= STOP_AFTER_FAILURES:
                raise TooManyFailures
    return runs


def describe(run: PhotoRun) -> str:
    """One progress line per photo."""
    calls = f"{run.model_calls} call{'' if run.model_calls == 1 else 's'}"
    cost = f"${run.cost:.6f}" if run.cost is not None else "cost ?"
    verdict = ""
    if run.failed:
        verdict = "failed, not scored (the message above says why)"
    elif run.correct:
        wrong = [name for name, ok in run.correct.items() if not ok]
        verdict = "all fields right" if not wrong else "wrong: " + ", ".join(wrong)
    passed = run.passed()
    if passed is not None and not run.failed:
        verdict = ("PASS" if passed else "FAIL") + (f", {verdict}" if verdict else "")
    name = f"{run.file} again" if run.kind == "duplicate" else run.file
    return f"{name:<29} {run.result:<14} {calls:<8} {run.seconds:>5.1f} s  {cost:>11}  {verdict}"


def summarize(model: str, runs: list[PhotoRun]) -> Summary:
    receipts = [run for run in runs if run.kind == "receipt" and not run.failed]
    costs = [run.cost for run in receipts]
    all_costs = [run.cost for run in runs]
    should_ask = [run for run in receipts if not plain(run.expected["currency"])]

    trouble: list[tuple[str, bool | None]] = []
    for kind, label in TROUBLE_CASES:
        cases = [run for run in runs if run.kind == kind]
        trouble.append((label, all(run.passed() for run in cases) if cases else None))

    mistakes = []
    for run in runs:
        for name, ok in run.correct.items():
            if not ok:
                got = plain((run.read or {}).get(name)) or "nothing"
                want = plain(run.expected[name]) or "nothing"
                mistakes.append(f'{run.file}, {name}: read "{got}", expected "{want}"')

    return Summary(
        model=model,
        receipts=len(receipts),
        correct={name: sum(run.correct[name] for run in receipts) for name in FIELDS},
        all_correct=sum(all(run.correct.values()) for run in receipts),
        asked=sum(run.result == "question" for run in receipts),
        should_ask=len(should_ask),
        asked_when_right=sum(run.result == "question" for run in should_ask),
        trouble=trouble,
        average_seconds=mean(run.seconds for run in receipts) if receipts else 0.0,
        slowest_seconds=max((run.seconds for run in receipts), default=0.0),
        average_cost=(
            sum(costs, Decimal(0)) / len(costs) if costs and None not in costs else None
        ),
        total_cost=sum(all_costs, Decimal(0)) if all_costs and None not in all_costs else None,
        average_calls=mean(run.model_calls for run in receipts) if receipts else 0.0,
        failures=sum(run.failed for run in runs),
        mistakes=mistakes,
    )


def share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "-"


def money(amount: Decimal | None) -> str:
    return "unknown" if amount is None else f"${amount:.4f}"


def report(summary: Summary) -> str:
    """The results as Markdown: readable in the terminal, and ready for the README."""
    lines = [
        f"# Test results: {summary.model}",
        "",
        f"Run on {date.today().isoformat()} with {summary.receipts} test receipts and the "
        "trouble cases, each sent through the full agent.",
        "",
        "| Field | Read correctly |",
        "|---|---|",
    ]
    lines += [f"| {name.capitalize()} | {share(summary.correct[name], summary.receipts)} |" for name in FIELDS]
    lines += [f"| All six | {share(summary.all_correct, summary.receipts)} |", ""]
    lines += ["| Trouble case | Result |", "|---|---|"]
    for label, passed in summary.trouble:
        lines.append(f"| {label} | {'passed' if passed else 'not run' if passed is None else 'FAILED'} |")
    lines += [
        "",
        f"- Asked a question on {summary.asked} of {summary.receipts} receipts, including "
        f"{summary.asked_when_right} of the {summary.should_ask} that show only $, where asking "
        "about the currency is right.",
        f"- Speed: {summary.average_seconds:.1f} s per receipt on average, "
        f"{summary.slowest_seconds:.1f} s at most.",
        f"- Cost: {money(summary.average_cost)} per receipt on average, "
        f"{money(summary.total_cost)} for the whole run.",
        f"- Model calls: {summary.average_calls:.1f} per receipt on average.",
    ]
    if summary.failures:
        lines.append(f"- {summary.failures} photos failed (model or connection errors) and aren't counted.")
    if summary.mistakes:
        lines += ["", "## Mistakes", ""] + [f"- {mistake}" for mistake in summary.mistakes]
    return "\n".join(lines)


def readme_row(summary: Summary) -> str:
    passed = sum(1 for _, ok in summary.trouble if ok)
    return (
        f"| `{summary.model}` | {share(summary.correct['date'], summary.receipts)} "
        f"| {share(summary.correct['total'], summary.receipts)} "
        f"| {share(summary.all_correct, summary.receipts)} | {passed} of {len(summary.trouble)} "
        f"| {summary.average_seconds:.1f} s | {money(summary.average_cost)} |"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Test the agent on the test receipts.")
    parser.add_argument("--model", help="model ID to use instead of MODEL_NAME from .env")
    parser.add_argument("--limit", type=int, help="test only the first N photos")
    args = parser.parse_args()

    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"Fix these in .env first:\n{error}")
        return 1
    model = args.model or settings.model_name
    rows = read_expected()[: args.limit] if args.limit else read_expected()
    print(f"Testing {model} on {len(rows)} photos. Each photo is one or more model requests.\n")

    try:
        runs = evaluate(settings, model, rows)
    except TooManyFailures:
        print(
            f"\nStopped: {STOP_AFTER_FAILURES} photos in a row failed, and the messages above say "
            "why. If the model ID ends in :free, today's free requests may be used up."
        )
        return 1

    summary = summarize(model, runs)
    text = report(summary)
    print("\n" + text)
    if args.limit:
        print("\nThis was a partial run, so the results weren't saved. Run without --limit to save them.")
    else:
        RESULTS_DIR.mkdir(exist_ok=True)
        path = RESULTS_DIR / (re.sub(r"[^A-Za-z0-9._-]+", "_", model) + ".md")
        path.write_text(text + "\n", encoding="utf-8")
        print(f"\nSaved to {path.relative_to(EVALS_DIR.parent)}")
    print(f"\nRow for the README's results table:\n{readme_row(summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
