"""The six receipt fields the model reads, and the fixed list of categories.

The prompt, the tool definitions and the checks all use these, so the field
names and categories are written down only here.
"""

from __future__ import annotations

CATEGORIES = [
    "Food",
    "Transport",
    "Office",
    "Software",
    "Travel",
    "Utilities",
    "Entertainment",
    "Other",
]

FIELDS = ["date", "merchant", "total", "tax", "currency", "category"]

# JSON Schema for the six fields, as the model fills them in.
# Amounts are text like "12.50", so the code can turn them into Decimal
# without going through float. null means "not shown, or can't be read".
RECEIPT_FIELDS_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {
            "type": ["string", "null"],
            "description": "Purchase date as YYYY-MM-DD, or null if it can't be read.",
        },
        "merchant": {
            "type": ["string", "null"],
            "description": "The shop's name as printed, or null if it can't be read.",
        },
        "total": {
            "type": ["string", "null"],
            "description": 'Amount paid, like "12.50", or null if it can\'t be read.',
        },
        "tax": {
            "type": ["string", "null"],
            "description": 'Total tax or VAT, like "1.25", or null if none is shown.',
        },
        "currency": {
            "type": ["string", "null"],
            "description": "3-letter currency code like EUR, or null if it isn't clear.",
        },
        "category": {
            "type": "string",
            "enum": CATEGORIES,
            "description": "The category that fits the expense best.",
        },
    },
    "required": FIELDS,
    "additionalProperties": False,
}
