"""The CSV files where receipts are saved. Each test writes to its own temporary folder."""

from datetime import date, datetime
from decimal import Decimal

from storage.expenses import COLUMNS, ExpenseStore

SAVED_AT = datetime(2026, 12, 16, 10, 42)


def add(store, chat_id=1, merchant="Coffee House", total="12.50", day=date(2026, 12, 15)):
    return store.add(
        chat_id,
        day=day,
        merchant=merchant,
        total=Decimal(total),
        tax=None,
        currency="EUR",
        category="Food",
        confirmed_by_user=False,
        saved_at=SAVED_AT,
    )


def test_the_first_save_creates_the_file_with_a_header(tmp_path):
    store = ExpenseStore(tmp_path)
    assert add(store) == 1
    lines = store.file_for(1).read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == ",".join(COLUMNS)
    assert lines[1] == "2026-12-15,Coffee House,12.50,,EUR,Food,No,2026-12-16 10:42"


def test_row_numbers_count_up(tmp_path):
    store = ExpenseStore(tmp_path)
    assert [add(store), add(store), add(store)] == [1, 2, 3]


def test_the_file_opens_correctly_in_excel(tmp_path):
    """One BOM at the very start, so Excel reads ü and Cyrillic as UTF-8."""
    store = ExpenseStore(tmp_path)
    add(store, merchant="Кафе Тёплый Очаг")
    add(store, merchant="Bäckerei Sonnenkorn")
    raw = store.file_for(1).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\xef\xbb\xbf") == 1
    assert [row["Merchant"] for row in store.rows(1)] == ["Кафе Тёплый Очаг", "Bäckerei Sonnenkorn"]


def test_matches_ignore_case_and_spaces_in_the_merchant(tmp_path):
    store = ExpenseStore(tmp_path)
    add(store, merchant="Coffee House")
    found = store.find_matches(1, "COFFEE  house", date(2026, 12, 15), Decimal("12.50"))
    assert [number for number, _ in found] == [1]


def test_a_different_date_or_total_is_not_a_match(tmp_path):
    store = ExpenseStore(tmp_path)
    add(store)
    assert store.find_matches(1, "Coffee House", date(2026, 12, 14), Decimal("12.50")) == []
    assert store.find_matches(1, "Coffee House", date(2026, 12, 15), Decimal("12.51")) == []


def test_each_chat_has_its_own_file(tmp_path):
    store = ExpenseStore(tmp_path)
    add(store, chat_id=1)
    assert store.rows(2) == []
    assert store.find_matches(2, "Coffee House", date(2026, 12, 15), Decimal("12.50")) == []
