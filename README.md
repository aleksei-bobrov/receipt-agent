# Receipt-to-sheet agent

Send a photo of a receipt to a Telegram bot. An AI agent reads it, checks it, asks you only when something is unclear, and saves it as a row you can open in Excel, Numbers or Google Sheets.

**Try it:** [@BeaverReceiptBot](https://t.me/BeaverReceiptBot). Send it photos from [`evals/receipts/`](evals/receipts), not your own receipts: photos are sent to an AI model provider to be read.

**Demo video:** TODO add the link

## The problem

Freelancers and small business owners keep receipts for expenses and type them into a spreadsheet by hand. This bot does the typing. It reads the photo, checks the numbers in code, and asks one short question when it can't be sure, so a wrong row is never saved quietly.

## What it does

| You send | The bot replies | Saved? |
|---|---|---|
| A clear receipt | `Saved: Coffee House, 12.50 EUR, Food` | Yes |
| A blurry photo | One question, like "Is the total 23.80 EUR?", with Yes / Edit buttons | After your answer, marked as confirmed |
| A receipt you already saved | "You already saved this one (Coffee House, 12.50 EUR, Dec 15). Save it again?" with Save anyway / Skip buttons | Only after Save anyway |
| A photo that isn't a receipt | "That doesn't look like a receipt." | No |
| `/export` | Your saved receipts as a CSV file | - |

Each receipt becomes one row with eight columns: Date, Merchant, Total, Tax, Currency, Category, Confirmed by user and Saved at. The currency is saved as printed, with no conversion.

## How it works

One agent with three tools. The model reads the photo and decides the next step. Plain code runs every check and every write, so a bad reading reaches the CSV file only after the user confirms it.

```mermaid
flowchart TD
    A["Photo sent in Telegram"] --> B["Model reads the six fields"]
    B --> C{"A receipt?"}
    C -->|no| D["Reply: That doesn't look like a receipt"]
    C -->|yes| E["check_receipt (code)"]
    E --> F{"Problems?"}
    F -->|yes| G["Model looks again, then asks the user one question"]
    G --> H["User answers: Yes, Edit or a typed value"]
    H --> I["save_expense (code): checks again, then writes the row"]
    F -->|no| J["find_duplicate (code)"]
    J --> K{"Already saved?"}
    K -->|no| I
    K -->|yes| L["Ask: Save anyway or Skip"]
    L -->|Save anyway| I
    L -->|Skip| M["Nothing saved"]
    I --> N["Reply: Saved: merchant, total, currency, category"]
```

| Tool | What it does, in code |
|---|---|
| `check_receipt` | Checks the six fields: merchant, date, total and currency are present; the date is real and not in the future; the total is above 0; the tax is below the total; the category is on the list |
| `find_duplicate` | Looks in the chat's saved receipts for the same date and total and the same merchant, ignoring case and spaces |
| `save_expense` | Runs the checks and the duplicate search again, then writes the row |

The six fields are date, merchant, total, tax, currency and category. The model returns null for anything it can't read and never guesses. Categories: Food, Transport, Office, Software, Travel, Utilities, Entertainment, Other. Amounts are handled as `Decimal`, never as floats.

**What the code enforces, so the prompt doesn't have to:**

- `save_expense` refuses a receipt with problems. The only problem a user can approve as it stands is a date in the future. Missing or broken values have to be fixed.
- Whether the user confirmed something is set by the bot when the user actually answers. The model can't claim it.
- A receipt that is already saved is saved again only after the user presses Save anyway, even if the model skips `find_duplicate`.
- At most 6 tool calls per message, then the bot stops and says it couldn't finish.
- If saving fails, the bot says so and nothing is saved.

The agent core (`agent/`) knows nothing about Telegram. `handle_message(chat_id, text, image)` returns a reply and its buttons, and the Telegram bot, the terminal chat, the tests and the evals all call that same function. The tool loop is written by hand, with no agent framework. A clean receipt usually takes a single model call, because the model may call all three tools in one turn and the code writes the "Saved" reply itself.

## Test receipts

There are no real receipts in this repo. `evals/make_receipts.py` draws 30 receipts for made-up shops, each marked TEST RECEIPT. They come in three languages (English, German, Russian) and five currencies (EUR, GBP, USD, KGS, KZT), plus receipts that show only `$`. They use several date and number formats (`15.12.2026`, `Nov 21, 2026`, `1.234,50`, `48 600,00`), with tax included, added or missing, tips, discounts, and cash with change. Each one is then "photographed" on a table: turned a little, in perspective, with a shadow, uneven light, noise and JPEG compression. Five more photos cover the trouble cases. Because the receipts are generated from the answers in `evals/expected.csv`, the right answers are exact.

| Trouble case | Expected behavior |
|---|---|
| Blurry photo | Asks the user a question before saving |
| Same receipt sent twice | Warns about the duplicate, saves only after Save anyway |
| Not a receipt (a landscape and a restaurant menu) | Says so, saves nothing |
| Receipt with no tax | Saves it with tax empty |
| Date in the future | Asks the user before saving |

## Results and model choice

The model is a setting (`MODEL_NAME`), so it can be swapped without code changes. Any model on [OpenRouter](https://openrouter.ai) that accepts images and supports tool calling works. I compared a free model and a paid one on the same 30 receipts and 5 trouble cases, each sent through the full agent (`python -m evals.run_evals --model MODEL_ID`):

| Model | Date | Total | All six fields | Trouble cases passed | Average time | Average cost |
|---|---|---|---|---|---|---|
| TODO paste the free model's row | | | | | | |
| TODO paste the paid model's row | | | | | | |

Accuracy is measured on the model's first reading of each photo, before any question to the user. Receipts that show only `$` should make the bot ask about the currency, and the results files count how often it did. The speed target is a reply within 15 seconds. Per-model details, including every mistake, are in [`evals/results/`](evals/results/).

TODO: say which model the live bot uses and why.

## Run it yourself

You need Python 3.10 or newer, a Telegram bot token from [@BotFather](https://t.me/BotFather) and an [OpenRouter](https://openrouter.ai) API key.

```bash
git clone https://github.com/aleksei-bobrov/receipt-agent.git
cd receipt-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                # then fill it in
python -m scripts.smoke_test        # checks .env, the data folder, Telegram and the model
python -m interfaces.telegram_bot   # starts the bot, stop it with Ctrl+C
```

| Setting in `.env` | Meaning |
|---|---|
| `TELEGRAM_BOT_TOKEN` | The bot's token from BotFather |
| `MODEL_NAME` | A model ID like `provider/model-name`. It must accept images and support tool calling |
| `MODEL_API_KEY` | The API key for the model provider |
| `MODEL_BASE_URL` | Empty means OpenRouter. Any OpenAI-compatible API works |
| `DATA_DIR` | Where receipts are saved, one CSV file per chat. Default: `data/` |
| `DAILY_LIMIT_PER_USER` | Receipts per chat per day. Default: 20 |
| `TIMEZONE` | Used for "date not in the future" and "saved at", like `Europe/Berlin`. Default: UTC |

More commands:

```bash
python -m scripts.chat_cli                   # chat with the agent in the terminal
python -m scripts.list_models                # models that read images and call tools, cheapest first
pytest                                       # offline tests with a scripted model: free, about a second
python -m evals.run_evals --model MODEL_ID   # score a model on the test receipts
```

The live bot runs on an Ubuntu VPS as a systemd service under its own user. It uses polling, so it needs no domain, certificate or open port. See [`deploy/README.md`](deploy/README.md).

## Safety and cost

- Secrets live only in `.env`, which git ignores. The repo is scanned with gitleaks before it goes public.
- Photos are downloaded into memory, sent to the model and dropped. They are never written to disk. The run log (`logs/runs.jsonl`) has one line per message with the time, model, tokens, cost, tools called and result, and never holds photos or message text. Chat ids are stored as short hashes.
- Cost limits: at most 6 tool calls per message and 20 receipts per chat per day by default. Give the API key a credit limit too, so a bug or a busy day can't spend more than you chose.
- Bad input never crashes the bot: stickers, voice messages, files that aren't images and very large files get "Send a photo of a receipt."

## Known limits

- **A plausible but wrong reading passes every check.** The checks catch impossible values, such as a missing total, a future date or tax above the total. They can't catch a 12.50 read as 21.50. The "Saved" reply shows the merchant and total so you can spot it, but there is no undo command yet.
- **The test photos are synthetic.** They are cleaner than most real phone photos, so accuracy on real receipts is probably lower than the table shows.
- **One photo is one receipt.** There are no line items and no currency conversion. A bare `$` or `kr` is ambiguous, so the bot asks.
- **Duplicates are matched on merchant, date and total only.**
- **Open questions and daily counters live in memory,** so a restart forgets them. Sending the photo again starts over.
- **Receipts are one CSV file per chat on the server's disk.** There is no database, no automatic backup and no delete command. That is fine for a demo, not for many users.
- **Photos go to a third-party model provider.** Free models may keep what they receive, so use them only for photos without personal details.
- **Free models are slow and have daily request limits.**

## Project layout

```
agent/        the agent: prompt, tools, checks, tool loop, model wrapper, image prep, run log
interfaces/   the Telegram bot, a thin layer around the agent
storage/      saving receipts to CSV files
evals/        test receipts, right answers, the test runner and its results
scripts/      smoke test, model list, read one photo, terminal chat
tests/        offline tests with a scripted model
deploy/       the systemd service and the server setup
```

## Possible next steps

- Google Sheets or a database as another storage module with the same functions.
- A fourth tool, `spending_summary(category, month)`, to answer "How much did I spend on transport in December?"
- A cheap model for the first reading and a strong model only for re-reads.
- PDF receipts, a simple upload web page as a second interface to the same agent, and invoices (the same pipeline with more fields).
