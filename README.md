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

## Run it on a server

The live bot runs on an Ubuntu VPS as a systemd service under its own Linux user. See [deploy/README.md](deploy/README.md).
