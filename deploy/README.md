# Running the bot on the server

The live bot runs on an Ubuntu 24.04 VPS as a systemd service that uses polling, so it needs no domain, HTTPS certificate or open port. It runs as its own Linux user, `receiptbot`, so its token and saved receipts are separate from any other bot on the server.

The Mac is the development machine, with the test bot. The server's `.env` holds the live bot's token, and its `data/` folder holds the live receipts.

## One-time setup

Push the latest code from the Mac first, because the server downloads it from GitHub. Then log in to the server as root.

1. Create the user:
   ```bash
   sudo useradd --create-home --shell /bin/bash receiptbot
   ```
2. Switch to it and create a deploy key, so the server can download the repo even while it's private:
   ```bash
   sudo -iu receiptbot
   ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 -C "receipt-agent server"
   cat ~/.ssh/id_ed25519.pub
   ```
   On GitHub, open the repo, then Settings → Deploy keys → Add deploy key. Paste the line that `cat` printed and leave "Allow write access" off. If the repo is public, you can skip the key and clone the `https://` address instead.
3. Still as `receiptbot`, download the code, install the packages and run the check:
   ```bash
   git clone git@github.com:aleksei-bobrov/receipt-agent.git   # answer "yes" if asked about github.com
   cd receipt-agent
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   cp .env.example .env && nano .env   # the LIVE bot's token
   chmod 600 .env
   .venv/bin/python -m scripts.smoke_test
   exit
   ```

## Start the bot

As root, get the latest code and install the service:

```bash
sudo -iu receiptbot git -C receipt-agent pull
sudo -iu receiptbot receipt-agent/.venv/bin/pip install -r receipt-agent/requirements.txt
sudo cp /home/receiptbot/receipt-agent/deploy/receipt-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now receipt-bot
sudo journalctl -u receipt-bot -f   # live logs; Ctrl+C stops watching, not the bot
```

`enable` also starts the bot again after every reboot.

## Deploy a new version

After `git push` on the Mac, on the server as root:

```bash
sudo -iu receiptbot git -C receipt-agent pull
sudo -iu receiptbot receipt-agent/.venv/bin/pip install -r receipt-agent/requirements.txt
sudo systemctl restart receipt-bot
sudo systemctl status receipt-bot
```

Python reads the code and `.env` only when the bot starts, so every change needs the restart.

## Back up the receipts

The CSV files in `/home/receiptbot/receipt-agent/data/` are the only copy of the live receipts. To copy them to the Mac, run this on the Mac:

```bash
mkdir -p ~/receipt-backups
scp -r root@YOUR_SERVER_IP:/home/receiptbot/receipt-agent/data ~/receipt-backups/$(date +%F)
```
