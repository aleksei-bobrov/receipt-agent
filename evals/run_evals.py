"""Step 4: test the agent on the test receipts and score one model.

Run it from the project folder, with the virtual environment active:

    python -m evals.run_evals                              # the model in MODEL_NAME
    python -m evals.run_evals --model provider/model-name
    python -m evals.run_evals --limit 5                    # the first 5 photos only
    python -m evals.run_evals --fresh                      # forget earlier progress

Every photo goes through the real agent, as if someone had sent it to the bot,
but the receipts are saved in a temporary folder, not in data/. The script
compares what the model read with evals/expected.csv, checks the trouble
cases, and reports accuracy, speed and cost.

Each finished photo is saved in evals/results/<model>.jsonl straight away. If
a run stops (a daily request limit, no connection, Ctrl+C), the same command
continues where it stopped. When every photo is done, the results go to
evals/results/<model>.md, ready for the README.

Each photo is one or more requests to the model: all 35 photos plus the
duplicate check take about 40 to 100 requests.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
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
    def key(self) -> tuple[str, str]:
        return (self.file, self.kind)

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

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["cost"] = str(self.cost) if self.cost is not None else None
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PhotoRun:
        cost = Decimal(data["cost"]) if data.get("cost") is not None else None
        return cls(**{**data, "cost": cost})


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
    over_15_seconds: int
    average_cost: Decimal | None
    total_cost: Decimal | None
    average_calls: float
    mistakes: list[str]


def read_expected() -> list[dict[str, str]]:
    with EXPECTED_FILE.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def units(rows: list[dict[str, str]]) -> list[tuple[str, str]]:
    """Everything a run has to do: each photo, plus the duplicate check."""
    keys = [(row["file"], row["kind"]) for row in rows]
    if any(row["file"] == DUPLICATE_SOURCE for row in rows):
        keys.append((DUPLICATE_SOURCE, "duplicate"))
    return keys


def progress_file(model: str) -> Path:
    return RESULTS_DIR / (re.sub(r"[^A-Za-z0-9._-]+", "_", model) + ".jsonl")


def load_progress(path: Path) -> dict[tuple[str, str], PhotoRun]:
    """The photos finished in earlier runs. A later line for the same photo replaces an earlier one."""
    done: dict[tuple[str, str], PhotoRun] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                run = PhotoRun.from_json(json.loads(line))
                done[run.key] = run
    return done


def append_progress(path: Path, run: PhotoRun) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(run.to_json(), ensure_ascii=False) + "\n")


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
    done: dict[tuple[str, str], PhotoRun] | None = None,
    save: Callable[[PhotoRun], None] = lambda run: None,
    model_call: Callable[..., ModelReply] = call_model,
    progress: Callable[[str], None] = print,
) -> tuple[list[PhotoRun], bool]:
    """Send the photos that aren't done yet, each to a fresh agent with an empty expense file.

    Every run that didn't fail goes to `save` right away. Returns this run's results, and
    whether it stopped early because several photos in a row failed.
    """
    done = done or {}
    runs: list[PhotoRun] = []
    failures_in_a_row = 0
    with tempfile.TemporaryDirectory() as temp:
        for number, row in enumerate(rows):
            if all(key in done for key in units([row])):
                continue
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
                sent.append(send(agent, reader, row, photo, "duplicate"))  # the same photo again
            for run in sent:
                runs.append(run)
                progress(describe(run))
                if run.failed:
                    failures_in_a_row += 1
                else:
                    failures_in_a_row = 0
                    save(run)
            if failures_in_a_row >= STOP_AFTER_FAILURES:
                return runs, True
    return runs, False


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
    runs = [run for run in runs if not run.failed]
    receipts = [run for run in runs if run.kind == "receipt"]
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
        over_15_seconds=sum(run.seconds > 15 for run in receipts),
        average_cost=(
            sum(costs, Decimal(0)) / len(costs) if costs and None not in costs else None
        ),
        total_cost=sum(all_costs, Decimal(0)) if all_costs and None not in all_costs else None,
        average_calls=mean(run.model_calls for run in receipts) if receipts else 0.0,
        mistakes=mistakes,
    )


def share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "-"


def money(amount: Decimal | None) -> str:
    return "unknown" if amount is None else f"${amount:.4f}"


def report(summary: Summary, note: str = "") -> str:
    """The results as Markdown: readable in the terminal, and ready for the README."""
    lines = [
        f"# Test results: {summary.model}",
        "",
        f"{date.today().isoformat()}: {summary.receipts} test receipts and the trouble cases, "
        "each sent through the full agent.",
    ]
    if note:
        lines += ["", note]
    lines += ["", "| Field | Read correctly |", "|---|---|"]
    lines += [f"| {name.capitalize()} | {share(summary.correct[name], summary.receipts)} |" for name in FIELDS]
    lines += [f"| All six | {share(summary.all_correct, summary.receipts)} |", ""]
    lines += ["| Trouble case | Result |", "|---|---|"]
    for label, passed in summary.trouble:
        lines.append(f"| {label} | {'passed' if passed else 'not run yet' if passed is None else 'FAILED'} |")
    lines += [
        "",
        f"- Asked a question on {summary.asked} of {summary.receipts} receipts, including "
        f"{summary.asked_when_right} of the {summary.should_ask} that show only $, where asking "
        "about the currency is right.",
        f"- Speed: {summary.average_seconds:.1f} s per receipt on average, "
        f"{summary.slowest_seconds:.1f} s at most; {summary.over_15_seconds} of "
        f"{summary.receipts} took longer than 15 s.",
        f"- Cost: {money(summary.average_cost)} per receipt on average, "
        f"{money(summary.total_cost)} in all.",
        f"- Model calls: {summary.average_calls:.1f} per receipt on average.",
    ]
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
    parser.add_argument("--fresh", action="store_true", help="forget earlier progress and start over")
    args = parser.parse_args()

    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"Fix these in .env first:\n{error}")
        return 1
    model = args.model or settings.model_name
    rows = read_expected()[: args.limit] if args.limit else read_expected()
    saved_progress = progress_file(model)
    if args.fresh:
        saved_progress.unlink(missing_ok=True)

    done = load_progress(saved_progress)
    todo = [key for key in units(rows) if key not in done]
    print(f"Testing {model}: {len(todo)} photos to go. Each photo is one or more model requests.")
    if done:
        print(f"Continuing: {len(done)} photos were finished earlier. Add --fresh to start over.")
    print()

    runs, stopped = evaluate(
        settings, model, rows, done=done, save=lambda run: append_progress(saved_progress, run)
    )
    results = dict(done)
    results.update({run.key: run for run in runs if not run.failed})
    left = [key for key in units(rows) if key not in results]
    if stopped:
        print(f"\nStopped: {STOP_AFTER_FAILURES} photos in a row failed, and the messages above say why.")
        print("If the model ID ends in :free, today's free requests may be used up.")

    summary = summarize(model, list(results.values()))
    if left:
        note = (
            f"Partial results: {len(left)} of {len(units(rows))} photos still to go. Run the same "
            "command again to continue."
        )
        print("\n" + report(summary, note))
        return 1 if stopped else 0

    text = report(summary)
    print("\n" + text)
    if args.limit:
        print("\nThis covered only the first photos, so the results file wasn't written.")
        return 0
    path = saved_progress.with_suffix(".md")
    path.write_text(text + "\n", encoding="utf-8")
    print(f"\nSaved to {path.relative_to(EVALS_DIR.parent)}")
    print(f"\nRow for the README's results table:\n{readme_row(summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
