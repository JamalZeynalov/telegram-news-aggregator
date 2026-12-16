# Telegram News Aggregator

Forwards posts from news channels on your own Telegram account into topic
groups (News, Memes, Crypto, ...), marks the sources read, and archives and
mutes them. You read only the topic groups.

## Setup

1. Get `api_id` / `api_hash` at https://my.telegram.org → API development tools.
2. `cp .env.example .env` and fill in both values.
3. Install:
   ```bash
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   ```
4. Run (first run asks for phone, login code, 2FA password):
   ```bash
   .venv/bin/python aggregator.py
   ```

## Managing topics

1. Create a bot with @BotFather (`/newbot`) and put its token in `.env` as `BOT_TOKEN`.
2. Start the aggregator, open your bot, press **Start**.
3. Use the command menu (`/menu`, `/add`, `/remove`, `/topics`, `/new Name`, `/delete`)
   or the inline buttons. Forward any channel post to the bot to route that channel.

Only your own account can use the bot.

## Autostart on macOS

```bash
./install_autostart.sh
```

## Never commit

`.env` (API keys, bot token), `account.session`, `bot.session` (logged-in Telegram session), `aggregator.db`.

## Desktop app

The aggregator serves a local API on `127.0.0.1:8765` (token in `.api_token`).
`app/index.html` is published as a Claude artifact with the `desktop` capability:
install it as a Mac app from the Claude desktop app. It starts the aggregator
service if needed, and lets you search sources and assign them to topics.
