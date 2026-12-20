"""News aggregator on your own Telegram account. This file only wires the parts together.

Channels are routed to topic groups (News, Memes, Crypto, ...). Every new post in a
routed channel goes to its topic group (delivery.py) and the channel is marked read.
Routed channels are archived and muted, so you only read the groups.

Your own bot (BOT_TOKEN in .env) posts into the groups (telegram_io.py); everything is
managed in the admin page (api.py), which the menu bar app shows.

Usage:
    python aggregator.py
"""

import asyncio
import logging
import os
import sys

from dotenv import load_dotenv
from telethon import TelegramClient, events, utils

import api
import database
import geo
from delivery import Delivery
from embedder import Embedder
from filters import Filters
from moderation import Moderation
from posts import Posts
from settings import Settings
from storage import Storage
from telegram_io import Albums, Telegram, has_media

HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("aggregator")

RECOVER_START = 2 * 60   # first look for missed posts this long after start: catch_up replays first
RECOVER_EVERY = 10 * 60


def is_source_post(event) -> bool:
    """New post in a channel or group (your own messages are skipped)."""
    return (event.is_channel or event.is_group) and not event.out


async def recover_missed(store: Storage, delivery: Delivery) -> None:
    """Now and then, recent posts of routed channels that live updates missed go through delivery."""
    await asyncio.sleep(RECOVER_START)
    while True:
        for chat_id in store.routed_ids():
            topic = store.route(chat_id)
            if not topic:
                continue
            try:
                await delivery.recover(topic, chat_id)
            except Exception as e:  # a channel you left or that's gone: try again next time
                log.warning("could not look for missed posts of %s: %s", chat_id, e)
        await asyncio.sleep(RECOVER_EVERY)


def listen(client: TelegramClient, store: Storage, telegram: Telegram, delivery: Delivery) -> None:
    """Telegram's events, handed to delivery."""
    albums = Albums()

    async def on_post(event):
        topic = store.route(event.chat_id)
        if not topic:
            return
        messages = [event.message]
        if event.message.grouped_id:  # an album comes as one message per photo
            messages = await albums.collect(event.chat_id, event.message)
            if not messages:
                return  # the handler of the album's first part delivers it
        await delivery.deliver(topic, telegram.incoming(await event.get_chat(), messages))

    async def on_edit(event):
        msg = event.message
        source_id, _ = utils.resolve_id(event.chat_id)  # posts keep a channel's bare id
        if not delivery.awaits_media(source_id, msg.id) or not has_media([msg]):
            return
        topic = store.route(event.chat_id)
        if topic:
            await delivery.media_added(topic, telegram.incoming(await event.get_chat(), [msg]))

    async def on_muted(event):
        """Muted sources: never forwarded, read the moment anything arrives."""
        await telegram.read_all(event.chat_id, event.id)

    client.add_event_handler(on_post, events.NewMessage(func=is_source_post))
    client.add_event_handler(on_edit, events.MessageEdited(func=is_source_post))
    client.add_event_handler(on_muted, events.NewMessage(incoming=True, func=lambda e: e.chat_id in store.muted_ids()))


async def run(client: TelegramClient, bot: TelegramClient, bot_token: str) -> None:
    db = database.connect(os.path.join(HERE, "aggregator.db"))
    store = Storage(db)
    settings = Settings(store)
    telegram = Telegram(client, bot, settings)
    embedder = Embedder(os.path.join(HERE, ".models"))
    places = geo.Places(db)
    filters = Filters(db, embedder, places)
    posts = Posts(db)
    delivery = Delivery(telegram, posts, filters, embedder, settings)
    moderation = Moderation(store, posts, filters, places, settings, telegram)

    asyncio.create_task(embedder.load())
    listen(client, store, telegram, delivery)  # before signing in: catch_up replays missed posts at once
    me = await telegram.start(bot_token, [t.chat_id for t, _ in store.topics()])
    await api.start(api.Deps(
        telegram=telegram, store=store, settings=settings, posts=posts, filters=filters, places=places,
        moderation=moderation, activity=delivery.activity, me=me, bot=telegram.bot_username,
    ), api.load_token(os.path.join(HERE, ".api_token")))
    log.info("Listening; the bot @%s posts into the groups", telegram.bot_username)
    recovering = asyncio.create_task(recover_missed(store, delivery))
    try:
        await asyncio.gather(client.run_until_disconnected(), bot.run_until_disconnected())
    finally:
        recovering.cancel()


def main() -> None:
    load_dotenv(os.path.join(HERE, ".env"))
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
    bot_token = os.environ.get("BOT_TOKEN", "").strip()
    if not bot_token:
        sys.exit("Add BOT_TOKEN=... to .env (create a bot with @BotFather).")
    api_id, api_hash = int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"]
    # flood_sleep_threshold: Telethon silently waits out FloodWait up to this many seconds.
    # catch_up: after a reconnect, fetch the updates missed meanwhile.
    client = TelegramClient(os.path.join(HERE, "account"), api_id, api_hash,
                            flood_sleep_threshold=300, catch_up=True)
    bot = TelegramClient(os.path.join(HERE, "bot"), api_id, api_hash)
    client.loop.run_until_complete(run(client, bot, bot_token))


if __name__ == "__main__":
    main()
