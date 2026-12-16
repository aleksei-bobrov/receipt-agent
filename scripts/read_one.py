"""Step 1: read receipt photos with a model and show what it read.

Run it from the project folder, with the virtual environment active:

    python -m scripts.read_one evals/receipts/receipt_03.jpg
    python -m scripts.read_one evals/receipts/ --model provider/model-name --limit 5

With one photo it prints everything the model sent back. With a folder it
reads every photo in it (or the first few, with --limit), prints one line
per photo, then the averages. Each photo is one request to the model.
Nothing is saved: this only shows how well a model reads receipts.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from agent.images import MAX_SIDE, PHOTO_SUFFIXES, NotAnImageError, PreparedImage, prepare_image
from agent.llm import ModelReply, call_model, image_part
from agent.prompt import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS
from config import Settings, SettingsError, load_settings

HEIC_SUFFIXES = {".heic", ".heif"}
HEIC_HINT = (
    "iPhone photos in HEIC format need converting first. On the Mac:\n"
    "  sips -s format jpeg IMG_1234.HEIC --out IMG_1234.jpg"
)


def read_photo(
    settings: Settings, path: Path, model: str, max_side: int
) -> tuple[PreparedImage, ModelReply]:
    """Prepare one photo and send it to the model with the prompt and the tools.

    Only the model's first answer is shown: normally its check_receipt call with the fields.
    """
    image = prepare_image(path.read_bytes(), max_side=max_side)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [image_part(image.jpeg), {"type": "text", "text": "Here is the photo."}],
        },
    ]
    return image, call_model(settings, messages, tools=TOOL_DEFINITIONS, model=model)


def money(cost: Decimal | None) -> str:
    return "cost unknown" if cost is None else f"${cost:.6f}"


def shorten(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def show_one(settings: Settings, path: Path, model: str, max_side: int) -> bool:
    """Read one photo and print everything the model sent back."""
    try:
        image, reply = read_photo(settings, path, model, max_side)
    except NotAnImageError as error:
        print(f"Can't read {path}: {error}.")
        if path.suffix.lower() in HEIC_SUFFIXES:
            print(HEIC_HINT)
        return False
    except Exception as error:  # API errors: a wrong key, an unknown model, no connection
        print(f"The model call failed: {settings.redact(f'{type(error).__name__}: {error}')}")
        return False

    print(
        f"Photo: {path} ({image.original_width}x{image.original_height}, "
        f"sent as {image.width}x{image.height}, {len(image.jpeg) // 1024} KB)"
    )
    print(f"Model: {model}\n")
    text = (reply.text or "").strip()
    if text:
        print(f"The model replied: {text}\n")
    for call in reply.tool_calls:
        if call.arguments is None:
            print(f"The model called {call.name}, but the arguments aren't valid JSON:")
            print(f"{call.raw_arguments}\n")
        else:
            print(f"The model called {call.name} with:")
            print(f"{json.dumps(call.arguments, indent=2, ensure_ascii=False)}\n")
    if not text and not reply.tool_calls:
        print("The model sent back nothing.\n")
    print(
        f"{reply.seconds:.1f} s, {reply.input_tokens:,} tokens in, "
        f"{reply.output_tokens:,} out, {money(reply.cost)}"
    )
    return True


def show_folder(
    settings: Settings, folder: Path, model: str, max_side: int, limit: int | None = None
) -> bool:
    """Read the photos in a folder (all, or the first `limit`) and print one line per photo."""
    photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in PHOTO_SUFFIXES)
    if not photos:
        print(f"No photos in {folder}. Looking for: {', '.join(sorted(PHOTO_SUFFIXES))}")
        return False
    if limit:
        photos = photos[:limit]  # each photo is one paid request, so try a few first

    print(f"Model: {model}, {len(photos)} photos\n")
    header = (
        f"{'photo':<22} {'date':<10} {'merchant':<20} {'total':>9} {'tax':>8} "
        f"{'cur':<4} {'category':<13} {'sec':>5} {'cost $':>9}"
    )
    print(header)
    print("-" * len(header))

    seconds: list[float] = []
    costs: list[Decimal] = []
    receipts = replies = failures = 0
    for path in photos:
        name = shorten(path.name, 22)
        try:
            _, reply = read_photo(settings, path, model, max_side)
        except NotAnImageError:
            hint = ", convert HEIC to JPEG first" if path.suffix.lower() in HEIC_SUFFIXES else ""
            print(f"{name:<22} can't read this file{hint}")
            failures += 1
            continue
        except Exception as error:  # API errors: report and go on with the next photo
            message = settings.redact(f"{type(error).__name__}: {error}")
            print(f"{name:<22} model call failed: {shorten(message, 90)}")
            failures += 1
            continue

        seconds.append(reply.seconds)
        if reply.cost is not None:
            costs.append(reply.cost)
        cost = f"{reply.cost:.6f}" if reply.cost is not None else "?"
        calls = [c for c in reply.tool_calls if c.name == "check_receipt"]
        fields = next((c.arguments for c in calls if c.arguments is not None), None)
        if fields is None:
            replies += 1
            if calls:
                said = "called check_receipt, but the fields aren't valid JSON"
            else:
                text = (reply.text or "").strip().replace("\n", " ")
                said = f"replied: {text}" if text else "sent back nothing"
            # The text fills the columns from date to category, so seconds and cost line up.
            print(f"{name:<22} {shorten(said, 69):<69} {reply.seconds:>5.1f} {cost:>9}")
            continue

        receipts += 1

        def cell(key: str, width: int) -> str:
            value = fields.get(key)
            return "-" if value is None else shorten(str(value), width)

        print(
            f"{name:<22} {cell('date', 10):<10} {cell('merchant', 20):<20} "
            f"{cell('total', 9):>9} {cell('tax', 8):>8} {cell('currency', 4):<4} "
            f"{cell('category', 13):<13} {reply.seconds:>5.1f} {cost:>9}"
        )

    print(f"\n{receipts} read as receipts, {replies} replies without a tool call, {failures} failed.")
    if seconds:
        average_cost = (
            money(sum(costs, Decimal(0)) / len(costs)) if costs else "cost unknown"
        )
        print(f"Average per photo: {sum(seconds) / len(seconds):.1f} s, {average_cost}.")
    if costs:
        print(f"Total cost: {money(sum(costs, Decimal(0)))}.")
    print("A dash (-) means the model returned null for that field.")
    return failures == 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read receipt photos with a model and show what it read."
    )
    parser.add_argument("path", type=Path, help="a photo, or a folder of photos")
    parser.add_argument("--model", help="model ID to use instead of MODEL_NAME from .env")
    parser.add_argument(
        "--limit",
        type=int,
        help="with a folder, read only the first N photos (each photo is one request)",
    )
    parser.add_argument(
        "--max-side",
        type=int,
        default=MAX_SIDE,
        help=f"shrink photos to this many pixels on the long side (default {MAX_SIDE}). "
        "Photos sent through Telegram are usually smaller, around 1280.",
    )
    args = parser.parse_args()

    try:
        settings = load_settings()
    except SettingsError as error:
        print(f"Fix these in .env first:\n{error}")
        return 1
    model = args.model or settings.model_name

    if args.path.is_dir():
        ok = show_folder(settings, args.path, model, args.max_side, args.limit)
    elif args.path.is_file():
        ok = show_one(settings, args.path, model, args.max_side)
    else:
        print(f"There's no file or folder at {args.path}.")
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
