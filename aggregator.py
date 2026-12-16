"""News aggregator on your own Telegram account.

Channels are routed to topic groups (News, Memes, Crypto, ...). Every new post
in a routed channel is forwarded to its topic group and the channel is marked
read. Routed channels are archived and muted, so you only read the groups.

Manage everything through your own bot (BOT_TOKEN in .env): command menu,
inline buttons, or forward a channel post to the bot.

Usage:
    python aggregator.py
"""

import asyncio
import logging
import os
import sys
import time

from dotenv import load_dotenv
from telethon import TelegramClient, events, utils
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError
from telethon.tl.functions.account import UpdateNotifySettingsRequest
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.types import Channel, InputNotifyPeer, InputPeerNotifySettings

import api
import bot_admin
import dedup as dd
from storage import Storage, Topic

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MUTE_FOREVER = 2**31 - 1
ARCHIVE_FOLDER = 1

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("aggregator")

# flood_sleep_threshold: Telethon silently waits out FloodWait up to this many seconds.
# catch_up: after the Mac wakes, fetch updates missed while asleep.
client = TelegramClient(
    os.path.join(HERE, "account"), API_ID, API_HASH,
    flood_sleep_threshold=300, catch_up=True,
)
store = Storage(os.path.join(HERE, "aggregator.db"))
bot = TelegramClient(os.path.join(HERE, "bot"), API_ID, API_HASH)
dedup = dd.Dedup(store.db, os.path.join(HERE, ".models"))


# ---------- forwarding ----------

def post_link(chat, msg_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{msg_id}"
    return f"https://t.me/c/{chat.id}/{msg_id}"


async def copy_as_text(target: int, chat, messages):
    """Fallback for channels that forbid forwarding: text + link to the original."""
    text = next((m.message for m in messages if m.message), "")
    title = utils.get_display_name(chat)
    link = post_link(chat, messages[0].id)
    body = f"📰 {title}\n\n{text}\n\n{link}" if text else f"📰 {title}\n{link}"
    return await client.send_message(target, body[:4096], link_preview=False)


def group_link(chat_id: int, msg_id: int) -> str:
    return f"https://t.me/c/{utils.resolve_id(chat_id)[0]}/{msg_id}"


def dedup_settings() -> tuple[str, float]:
    mode = store.get_setting("dedup_mode") or dd.DEFAULT_MODE
    threshold = float(store.get_setting("dedup_threshold") or dd.DEFAULT_THRESHOLD)
    return mode, threshold


async def forward(topic: Topic, chat, messages) -> int:
    """Forward (or copy) the post into the topic group; returns the new message id."""
    try:
        sent = await client.forward_messages(topic.chat_id, messages)
        return (sent[0] if isinstance(sent, list) else sent).id
    except ChatForwardsRestrictedError:
        return (await copy_as_text(topic.chat_id, chat, messages)).id
    except FloodWaitError as e:
        log.warning("FloodWait %ss, retrying", e.seconds)
        await asyncio.sleep(e.seconds + 1)
        return await forward(topic, chat, messages)


async def add_to_note(topic: Topic, match: dd.Match, line: str) -> None:
    """'on' mode: one reply under the first post that lists every repeat."""
    if match.note_msg:
        note = await client.get_messages(topic.chat_id, ids=match.note_msg)
        if note:
            await client.edit_message(topic.chat_id, match.note_msg, f"{note.message}\n{line}"[:4096],
                                      link_preview=False)
            return
    note = await client.send_message(topic.chat_id, f"🔁 Також писали:\n{line}",
                                     reply_to=match.fwd_msg, link_preview=False)
    dedup.set_note(match.post_id, note.id)


async def deliver(topic: Topic, chat, messages) -> None:
    title = utils.get_display_name(chat)
    source_link = post_link(chat, messages[0].id)
    mode, threshold = dedup_settings()
    sig = match = None
    if mode != "off":
        try:
            sig = await dedup.signature(client, messages)
            match = dedup.find(topic.id, chat.id, sig, threshold)
        except Exception:
            log.exception("dedup check failed")
    pct = f"{match.score:.0%}" if match else ""

    if match and mode == "on":
        try:
            await add_to_note(topic, match, f"• {title} · {pct} · {source_link}")
        except Exception:
            log.exception("dedup note failed")
        status = "dup"
    else:
        fwd_id = await forward(topic, chat, messages)
        if match:  # shadow mode: forward anyway and flag it
            kind = "картинка" if match.kind == "image" else "текст"
            await client.send_message(
                topic.chat_id,
                f"🔁 Схоже на пост від «{match.source_title}» ({kind}, {pct})\n"
                f"{group_link(match.fwd_chat, match.fwd_msg)}",
                reply_to=fwd_id, link_preview=False)
        if sig is not None:
            dedup.remember(topic.id, chat.id, title, source_link, topic.chat_id, fwd_id, sig)
        status = "similar" if match else ""

    await client.send_read_acknowledge(chat, max_id=max(m.id for m in messages))
    log.info("%s → %s #%s%s", title, topic.name, messages[0].id,
             f" [{status} {pct} ~ {match.source_title}]" if match else "")
    api.activity.append({"t": time.time(), "source": title, "topic": topic.name, "status": status,
                         "score": match.score if match else None,
                         "like": match.source_title if match else None})


def is_source_post(event) -> bool:
    """New post in a channel or group (your own messages are skipped)."""
    out = event.messages[0].out if hasattr(event, "messages") else event.out
    return (event.is_channel or event.is_group) and not out


@client.on(events.NewMessage(func=is_source_post))
async def on_post(event):
    if event.message.grouped_id:  # album parts are handled by on_album
        return
    topic = store.route(event.chat_id)
    if topic:
        await deliver(topic, await event.get_chat(), [event.message])


@client.on(events.Album(func=is_source_post))
async def on_album(event):
    topic = store.route(event.chat_id)
    if topic:
        await deliver(topic, await event.get_chat(), event.messages)


# ---------- helpers for the admin bot ----------

async def archive_and_mute(channel: Channel) -> None:
    await client.edit_folder(channel, ARCHIVE_FOLDER)
    await client(UpdateNotifySettingsRequest(
        peer=InputNotifyPeer(await client.get_input_entity(channel)),
        settings=InputPeerNotifySettings(mute_until=MUTE_FOREVER),
    ))


async def create_group(title: str, about: str) -> int:
    result = await client(CreateChannelRequest(title=title, about=about, megagroup=True))
    return utils.get_peer_id(result.chats[0])


async def run() -> None:
    if not BOT_TOKEN:
        sys.exit("Add BOT_TOKEN=... to .env (create a bot with @BotFather).")
    await client.start()
    await bot.start(bot_token=BOT_TOKEN)
    me = await client.get_me()
    bot_admin.register(bot, bot_admin.Deps(
        client=client, store=store, owner_id=me.id,
        archive_and_mute=archive_and_mute, create_group=create_group,
    ))
    await bot_admin.set_commands(bot)
    bot_me = await bot.get_me()
    await api.start(api.Deps(
        client=client, store=store, archive_and_mute=archive_and_mute,
        create_group=create_group, me=utils.get_display_name(me), bot=bot_me.username,
    ), api.load_token(os.path.join(HERE, ".api_token")))
    asyncio.create_task(dedup.load_model())
    log.info("Listening… manage topics via @%s", bot_me.username)
    await asyncio.gather(client.run_until_disconnected(), bot.run_until_disconnected())


if __name__ == "__main__":
    client.loop.run_until_complete(run())
