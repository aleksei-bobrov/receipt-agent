# Receipt-to-sheet agent

Send a photo of a receipt to a Telegram bot. The agent reads it, checks it, asks only when something is unclear, and saves it to your expense list. `/export` sends the list as a CSV file that opens in Excel, Numbers or Google Sheets.

**Status:** work in progress. How it works, test results and a demo come when it's finished.

## Run it locally

You need Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then fill it in
```

Check that the data folder, Telegram and the model are set up:

```bash
python -m scripts.smoke_test
```

Saved receipts go in `data/`, one CSV file per chat. Git ignores that folder.

## Run the bot

```bash
python -m interfaces.telegram_bot
```

Then message your bot in Telegram, and stop it with Ctrl+C. On the Mac, use the test bot's token: the live bot runs on the server, and one token can't run in two places. `/export` sends your saved receipts as a CSV file.

## Try it in the terminal

```bash
python -m scripts.chat_cli
```

Type a photo's path, like `evals/receipts/receipt_03.jpg`, to send it. Answer with text, or type a button's name: Yes, Edit, Save anyway or Skip.

## Tests

```bash
pytest
```

The tests use a scripted model instead of a real one, so they cost nothing and take about a second.

## Testing a model

```bash
python -m evals.run_evals --model MODEL_ID
```

This sends all 35 test photos through the agent, compares what the model read with `evals/expected.csv`, checks the trouble cases, and measures speed and cost. Each full run saves its results in `evals/results/`. One run is about 40 to 100 model requests; add `--limit 5` to try a few photos first.

## Test receipts

The photos in `evals/receipts/` are made-up receipts drawn by `evals/make_receipts.py`, each marked TEST RECEIPT, with the right answers in `evals/expected.csv`. They cover four languages, six currencies, several date and number formats, tips, discounts and cash with change, plus the trouble cases: a blurry photo, a receipt without tax, a date in the future, a menu and a photo that isn't a receipt.

## Run it on a server

The live bot runs on an Ubuntu VPS as a systemd service under its own Linux user. See [deploy/README.md](deploy/README.md).
