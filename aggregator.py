"""News aggregator on your own Telegram account.

Channels are routed to topic groups (News, Memes, Crypto, ...). Every new post
in a routed channel is forwarded to its topic group and the channel is marked
read. Routed channels are archived and muted, so you only read the groups.

Manage everything from the "⚙️ Агрегатор" chat the script creates on first run.
Send /help there.

Usage:
    python aggregator.py
"""

import asyncio
import logging
import os
import re

from dotenv import load_dotenv
from telethon import TelegramClient, events, utils
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError
from telethon.tl.functions.account import UpdateNotifySettingsRequest
from telethon.tl.functions.channels import CreateChannelRequest, JoinChannelRequest
from telethon.tl.types import (
    Channel,
    InputNotifyPeer,
    InputPeerNotifySettings,
    PeerChannel,
)

from storage import Storage, Topic

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
CONTROL_TITLE = "⚙️ Агрегатор"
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

HELP = """Команди (пиши тут, в цьому чаті):

/new Назва — створити нову групу-тему
/topics — список тем
/add Назва @канал1 @канал2 — додати канали в тему
/add Назва | Назва каналу, Інший канал — за назвою каналу
/add Назва — у відповідь на пересланий пост з каналу
/remove @канал або /remove Назва каналу — прибрати з агрегатора
/channels [Назва] — які канали куди йдуть
/unsorted — канали, не привʼязані до жодної теми
/delete Назва — видалити тему (сама група в Telegram лишиться)

Додані канали автоматично архівуються й замʼючуються.
Канал може бути тільки в одній темі: /add в іншу тему переносить його."""


# ---------- forwarding ----------

def post_link(chat, msg_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{msg_id}"
    return f"https://t.me/c/{chat.id}/{msg_id}"


async def copy_as_text(target: int, chat, messages) -> None:
    """Fallback for channels that forbid forwarding: text + link to the original."""
    text = next((m.message for m in messages if m.message), "")
    title = utils.get_display_name(chat)
    link = post_link(chat, messages[0].id)
    body = f"📰 {title}\n\n{text}\n\n{link}" if text else f"📰 {title}\n{link}"
    await client.send_message(target, body[:4096], link_preview=False)


async def deliver(topic: Topic, chat, messages) -> None:
    try:
        await client.forward_messages(topic.chat_id, messages)
    except ChatForwardsRestrictedError:
        await copy_as_text(topic.chat_id, chat, messages)
    except FloodWaitError as e:
        log.warning("FloodWait %ss, retrying", e.seconds)
        await asyncio.sleep(e.seconds + 1)
        return await deliver(topic, chat, messages)
    await client.send_read_acknowledge(chat, max_id=max(m.id for m in messages))
    log.info("%s → %s #%s", utils.get_display_name(chat), topic.name, messages[0].id)


def is_channel_post(event) -> bool:
    return event.is_channel and not event.is_group


@client.on(events.NewMessage(func=is_channel_post))
async def on_post(event):
    if event.message.grouped_id:  # album parts are handled by on_album
        return
    topic = store.route(event.chat_id)
    if topic:
        await deliver(topic, await event.get_chat(), [event.message])


@client.on(events.Album(func=is_channel_post))
async def on_album(event):
    topic = store.route(event.chat_id)
    if topic:
        await deliver(topic, await event.get_chat(), event.messages)


# ---------- admin commands ----------

CHANNEL_REF = re.compile(r"^(@\w+|(https?://)?t\.me/\S+)$")


def split_args(text: str) -> tuple[str, list[str]]:
    """'/add Крипто @a t.me/b' -> ('Крипто', ['@a', 't.me/b']).
    '/add Меми | LUM, Мем Палата №7' -> ('Меми', ['LUM', 'Мем Палата №7'])."""
    body = text.split(maxsplit=1)[1] if len(text.split(maxsplit=1)) > 1 else ""
    if "|" in body:
        left, right = body.split("|", 1)
        return left.strip(), [r.strip() for r in right.split(",") if r.strip()]
    words = body.split()
    refs = [w for w in words if CHANNEL_REF.match(w)]
    name = " ".join(w for w in words if not CHANNEL_REF.match(w))
    return name, refs


async def channel_from_reply(event) -> Channel | None:
    reply = await event.get_reply_message()
    if not reply or not reply.fwd_from or not isinstance(reply.fwd_from.from_id, PeerChannel):
        return None
    return await client.get_entity(reply.fwd_from.from_id)


def normalize(title: str) -> str:
    return "".join(ch for ch in title.casefold() if ch.isalnum())


async def find_by_title(query: str) -> Channel:
    """Find a subscribed channel by (part of) its title."""
    q = normalize(query)
    matches = [
        d.entity async for d in client.iter_dialogs()
        if d.is_channel and not d.is_group and q in normalize(d.name)
    ]
    exact = [c for c in matches if normalize(c.title) == q]
    if exact:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError("не знайшов серед твоїх каналів")
    raise ValueError("кілька збігів: " + ", ".join(c.title for c in matches[:5]))


async def resolve_channel(ref: str) -> Channel:
    entity = await client.get_entity(ref) if CHANNEL_REF.match(ref) else await find_by_title(ref)
    if not isinstance(entity, Channel) or not entity.broadcast:
        raise ValueError("це не канал")
    if entity.left:
        await client(JoinChannelRequest(entity))
    return entity


async def archive_and_mute(channel: Channel) -> None:
    await client.edit_folder(channel, ARCHIVE_FOLDER)
    await client(UpdateNotifySettingsRequest(
        peer=InputNotifyPeer(await client.get_input_entity(channel)),
        settings=InputPeerNotifySettings(mute_until=MUTE_FOREVER),
    ))


async def create_group(title: str, about: str) -> int:
    result = await client(CreateChannelRequest(title=title, about=about, megagroup=True))
    return utils.get_peer_id(result.chats[0])


async def cmd_new(event, name, refs):
    if not name:
        return "Вкажи назву: /new Крипто"
    if store.topic(name):
        return f"Тема «{name}» вже існує."
    chat_id = await create_group(name, f"Агрегатор новин: {name}")
    store.add_topic(name, chat_id)
    return f"✅ Створено групу «{name}». Тепер: /add {name} @канал"


async def cmd_topics(event, name, refs):
    rows = store.topics()
    if not rows:
        return "Тем ще немає. Створи: /new Новини"
    return "Теми:\n" + "\n".join(f"• {t.name} — {n} кан." for t, n in rows)


async def cmd_add(event, name, refs):
    topic = store.topic(name)
    if not topic:
        return f"Немає теми «{name}». Список: /topics"
    channels, errors = [], []
    replied = await channel_from_reply(event)
    if replied:
        channels.append(replied)
    for ref in refs:
        try:
            channels.append(await resolve_channel(ref))
        except Exception as e:  # noqa: BLE001 — report any lookup failure to the user
            errors.append(f"{ref}: {e}")
    if not channels and not errors:
        return "Вкажи @канал або відповідай на пересланий пост з каналу."
    for ch in channels:
        store.set_route(utils.get_peer_id(ch), ch.title, topic)
        await archive_and_mute(ch)
    lines = [f"✅ {ch.title} → {topic.name}" for ch in channels]
    lines += [f"⚠️ {e}" for e in errors]
    return "\n".join(lines)


async def cmd_remove(event, name, refs):
    targets = []
    replied = await channel_from_reply(event)
    if replied:
        targets.append(replied)
    for ref in refs or ([name] if name else []):
        try:
            targets.append(await resolve_channel(ref))
        except Exception as e:  # noqa: BLE001
            return f"⚠️ {ref}: {e}"
    if not targets:
        return "Вкажи @канал або відповідай на пересланий пост."
    return "\n".join(
        f"🗑 {ch.title} прибрано" if store.remove_route(utils.get_peer_id(ch))
        else f"ℹ️ {ch.title} і так не в агрегаторі"
        for ch in targets
    )


async def cmd_channels(event, name, refs):
    topic = store.topic(name) if name else None
    if name and not topic:
        return f"Немає теми «{name}»."
    rows = store.channels(topic)
    if not rows:
        return "Каналів ще немає."
    return "\n".join(f"• {title} → {t}" for title, t in rows)


async def cmd_unsorted(event, name, refs):
    routed = store.routed_ids()
    names = [
        d.name async for d in client.iter_dialogs()
        if d.is_channel and not d.is_group and d.id not in routed
    ]
    if not names:
        return "Усі канали розподілені."
    return "Не в агрегаторі:\n" + "\n".join(f"• {n}" for n in names)


async def cmd_delete(event, name, refs):
    topic = store.topic(name)
    if not topic:
        return f"Немає теми «{name}»."
    store.delete_topic(topic)
    return f"🗑 Тему «{topic.name}» видалено. Її канали більше не пересилаються."


async def cmd_help(event, name, refs):
    return HELP


COMMANDS = {
    "new": cmd_new, "topics": cmd_topics, "add": cmd_add, "remove": cmd_remove,
    "channels": cmd_channels, "unsorted": cmd_unsorted, "delete": cmd_delete,
    "help": cmd_help, "start": cmd_help,
}


async def on_command(event):
    cmd = event.raw_text.split()[0][1:].split("@")[0].lower()
    handler = COMMANDS.get(cmd)
    if not handler:
        return await event.reply("Невідома команда. /help")
    name, refs = split_args(event.raw_text)
    try:
        await event.reply(await handler(event, name, refs))
    except Exception as e:  # noqa: BLE001 — keep the aggregator alive, show the error
        log.exception("command failed")
        await event.reply(f"⚠️ Помилка: {e}")


async def ensure_control_chat() -> int:
    saved = store.get_setting("control_chat")
    if saved:
        return int(saved)
    chat_id = await create_group(CONTROL_TITLE, "Керування агрегатором новин")
    store.set_setting("control_chat", str(chat_id))
    await client.send_message(chat_id, HELP)
    log.info("Created control chat %s", chat_id)
    return chat_id


async def run() -> None:
    control = await ensure_control_chat()
    client.add_event_handler(
        on_command, events.NewMessage(chats=control, outgoing=True, pattern=r"^/")
    )
    log.info("Listening… manage topics in «%s»", CONTROL_TITLE)
    await client.run_until_disconnected()


if __name__ == "__main__":
    with client:
        client.loop.run_until_complete(run())
