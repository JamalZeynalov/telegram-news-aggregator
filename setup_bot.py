"""Create the admin bot through @BotFather from your own account.

Writes the token straight into .env (never prints it) and presses Start in the
new bot for you. Run once, while the aggregator is stopped:

    python setup_bot.py
"""

import os
import random
import re
import sys

from dotenv import load_dotenv
from telethon import TelegramClient

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, ".env")
load_dotenv(ENV)

BOT_NAME = "Агрегатор новин"
TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")


def save_token(token: str) -> None:
    lines = [l for l in open(ENV).read().splitlines() if not l.startswith("BOT_TOKEN=")]
    lines.append(f"BOT_TOKEN={token}")
    with open(ENV, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(ENV, 0o600)


async def main(client: TelegramClient) -> None:
    if os.environ.get("BOT_TOKEN"):
        sys.exit("BOT_TOKEN already set in .env, nothing to do.")
    async with client.conversation("BotFather", timeout=30) as conv:
        await conv.send_message("/newbot")
        await conv.get_response()
        await conv.send_message(BOT_NAME)
        await conv.get_response()
        for _ in range(5):
            username = f"news_agg_{random.randint(1000, 99999)}_bot"
            await conv.send_message(username)
            reply = (await conv.get_response()).raw_text
            token = TOKEN_RE.search(reply)
            if token:
                save_token(token.group(0))
                print(f"Created @{username}, token saved to .env")
                break
        else:
            sys.exit("BotFather did not accept a username; try again later.")
    await client.send_message(username, "/start")
    print(f"Sent /start to @{username}")


if __name__ == "__main__":
    client = TelegramClient(
        os.path.join(HERE, "account"),
        int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"],
    )
    with client:
        client.loop.run_until_complete(main(client))
