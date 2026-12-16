"""Saved receipts: one CSV file per chat, in the data folder.

CSV is plain text. It opens in Excel, Numbers or Google Sheets, and Python
reads and writes it with the built-in csv module, so there are no accounts
or keys to set up. Each chat has its own file, so people who try the bot
never see each other's receipts.

Step 0 only defines the columns and where the files go. Saving rows and
finding duplicates come in Step 2.
"""

from __future__ import annotations

from pathlib import Path

from config import Settings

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


def expenses_file(settings: Settings, chat_id: int) -> Path:
    """The CSV file for one chat, like data/expenses_123456789.csv."""
    return settings.data_dir / f"expenses_{chat_id}.csv"
