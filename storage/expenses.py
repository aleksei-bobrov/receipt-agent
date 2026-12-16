"""Saved receipts: one CSV file per chat, in the data folder.

CSV is plain text. It opens in Excel, Numbers or Google Sheets, and Python
reads and writes it with the built-in csv module, so there are no accounts
or keys to set up. Each chat has its own file, so people who try the bot
never see each other's receipts.
"""

from __future__ import annotations

import csv
import threading
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

# The file's columns, in order (from the requirements).
COLUMNS = [
    "Date",
    "Merchant",
    "Total",
    "Tax",
    "Currency",
    "Category",
    "Confirmed by user",
    "Saved at",
]


class ExpenseStore:
    """Reads and adds rows in the chats' CSV files. Safe to use from several threads."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._lock = threading.Lock()

    def file_for(self, chat_id: int) -> Path:
        """The CSV file for one chat, like data/expenses_123456789.csv."""
        return self.data_dir / f"expenses_{chat_id}.csv"

    def rows(self, chat_id: int) -> list[dict[str, str]]:
        """Every saved row for the chat, oldest first. Each row maps column name to text."""
        path = self.file_for(chat_id)
        if not path.is_file():
            return []
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return list(csv.DictReader(handle))

    def find_matches(
        self, chat_id: int, merchant: str, day: date, total: Decimal
    ) -> list[tuple[int, dict[str, str]]]:
        """Saved rows with the same date and total, and the same merchant ignoring case and spaces.

        Returns (row number, row) pairs; row 1 is the first saved receipt.
        """
        wanted = _merchant_key(merchant)
        return [
            (number, row)
            for number, row in enumerate(self.rows(chat_id), start=1)
            if row.get("Date") == day.isoformat()
            and _same_amount(row.get("Total"), total)
            and _merchant_key(row.get("Merchant", "")) == wanted
        ]

    def add(
        self,
        chat_id: int,
        *,
        day: date,
        merchant: str,
        total: Decimal,
        tax: Decimal | None,
        currency: str,
        category: str,
        confirmed_by_user: bool,
        saved_at: datetime,
    ) -> int:
        """Add one row at the end of the chat's file and return its row number."""
        values = [
            day.isoformat(),
            merchant,
            f"{total:.2f}",
            f"{tax:.2f}" if tax is not None else "",
            currency,
            category,
            "Yes" if confirmed_by_user else "No",
            saved_at.strftime("%Y-%m-%d %H:%M"),
        ]
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            path = self.file_for(chat_id)
            is_new = not path.is_file()
            # A new file starts with a BOM, so Excel shows letters like ü and Cyrillic correctly.
            with path.open("a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as handle:
                writer = csv.writer(handle)
                if is_new:
                    writer.writerow(COLUMNS)
                writer.writerow(values)
            return len(self.rows(chat_id))


def _merchant_key(merchant: str) -> str:
    return "".join(merchant.lower().split())


def _same_amount(text: str | None, amount: Decimal) -> bool:
    try:
        return Decimal(text or "") == amount
    except InvalidOperation:
        return False
