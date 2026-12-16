"""List OpenRouter models that can read images and call tools, cheapest first.

Run it from the project folder, with the virtual environment active:

    python -m scripts.list_models
    python -m scripts.list_models --search openai

Prices are in US dollars per million tokens. Models whose ID ends in :free
cost nothing, but they may keep what you send, so use them only for photos
without personal details.
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx  # installed with the openai package

MODELS_URL = "https://openrouter.ai/api/v1/models"
PER_MILLION = Decimal(1_000_000)


def price_per_million(value: Any) -> Decimal | None:
    """OpenRouter gives prices in dollars per token, as text. A negative price means it varies."""
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return None if price < 0 else price * PER_MILLION


def candidate_rows(models: list[dict[str, Any]]) -> list[tuple[Decimal | None, Decimal | None, str]]:
    """Models that accept images and support tools, cheapest input price first."""
    rows = []
    for model in models:
        inputs = (model.get("architecture") or {}).get("input_modalities") or []
        parameters = model.get("supported_parameters") or []
        if "image" not in inputs or "tools" not in parameters:
            continue
        pricing = model.get("pricing") or {}
        rows.append(
            (
                price_per_million(pricing.get("prompt")),
                price_per_million(pricing.get("completion")),
                str(model.get("id", "?")),
            )
        )
    # Unknown prices go last.
    rows.sort(key=lambda row: (row[0] is None, row[0] or 0, row[1] or 0, row[2]))
    return rows


def show_price(price: Decimal | None) -> str:
    if price is None:
        return "varies"
    if price == 0:
        return "free"
    return f"{price:.3f}" if price < 1 else f"{price:.2f}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="List OpenRouter models that can read images and call tools."
    )
    parser.add_argument("--search", default="", help="only show model IDs that contain this text")
    args = parser.parse_args()

    try:
        response = httpx.get(
            MODELS_URL,
            params={"input_modalities": "image", "supported_parameters": "tools"},
            timeout=30,
        )
        response.raise_for_status()
        models = response.json()["data"]
    except (httpx.HTTPError, KeyError, ValueError) as error:
        print(f"Couldn't get the model list from OpenRouter: {error}")
        return 1

    rows = [row for row in candidate_rows(models) if args.search.lower() in row[2].lower()]
    if not rows:
        print("No models match.")
        return 1

    print(f"{'input $/1M':>11} {'output $/1M':>12}  model ID (use it as MODEL_NAME or --model)")
    for prompt_price, completion_price, model_id in rows:
        print(f"{show_price(prompt_price):>11} {show_price(completion_price):>12}  {model_id}")
    print(
        f"\n{len(rows)} model{'' if len(rows) == 1 else 's'}. Free ones (:free) may keep what "
        "you send, so use them only for photos without personal details."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
