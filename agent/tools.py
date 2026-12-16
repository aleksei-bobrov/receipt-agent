"""The tools the model can call, in the format the chat API expects.

Step 1 only describes check_receipt, so we can see what the model reads.
Step 2 adds the code behind it, plus find_duplicate and save_expense.
"""

from __future__ import annotations

from agent.receipt import RECEIPT_FIELDS_SCHEMA

CHECK_RECEIPT_TOOL = {
    "type": "function",
    "function": {
        "name": "check_receipt",
        "description": (
            "Check the fields read from a receipt photo. Returns ok, or a list of problems "
            "such as a missing total or a date in the future."
        ),
        "parameters": RECEIPT_FIELDS_SCHEMA,
    },
}
