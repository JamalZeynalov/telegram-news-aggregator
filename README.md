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

On first run the script creates the chat **⚙️ Агрегатор** in your account.
Send commands there:

| Command | Effect |
|---|---|
| `/new Name` | create a topic group |
| `/add Name @ch1 @ch2` | route channels to a topic (or reply `/add Name` to a forwarded post) |
| `/remove @ch` | stop aggregating a channel |
| `/topics`, `/channels [Name]`, `/unsorted` | inspect |
| `/delete Name` | delete a topic (the Telegram group stays) |

## Autostart on macOS

```bash
./install_autostart.sh
```

## Never commit

`.env` (API keys), `account.session` (logged-in Telegram session), `aggregator.db`.
