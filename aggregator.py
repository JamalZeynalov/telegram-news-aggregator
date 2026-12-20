"""News aggregator on your own Telegram account.

Channels are routed to topic groups (News, Memes, Crypto, ...). Every new post
in a routed channel is forwarded to its topic group and the channel is marked
read. Routed channels are archived and muted, so you only read the groups.

Your own bot (BOT_TOKEN in .env) posts into the groups; everything is managed in
the admin page (api.py), which the menu bar app shows.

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
from telethon.tl.functions.bots import ResetBotCommandsRequest
from telethon.tl.functions.channels import CreateChannelRequest, EditAdminRequest
from telethon.tl.types import (
    BotCommandScopeDefault, Channel, ChatAdminRights, InputNotifyPeer, InputPeerNotifySettings,
    MessageMediaWebPage, PeerChannel,
)

import ads
import api
import database
import dedup as dd
import geo
import reasons
from reasons import Reason
from embedder import Embedder
from filters import Filters
from posts import Posts
from settings import Settings
from storage import Storage, Topic

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MUTE_FOREVER = 2**31 - 1
RELAY_TITLE = "Агрегатор · буфер"
ARCHIVE_FOLDER = 1

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("aggregator")

# flood_sleep_threshold: Telethon silently waits out FloodWait up to this many seconds.
# catch_up: after the Mac wakes, fetch updates missed while asleep.
client = TelegramClient(
    os.path.join(HERE, "account"), API_ID, API_HASH,
    flood_sleep_threshold=300, catch_up=True,
)
db = database.connect(os.path.join(HERE, "aggregator.db"))
store = Storage(db)
settings = Settings(store)
bot = TelegramClient(os.path.join(HERE, "bot"), API_ID, API_HASH)
embedder = Embedder(os.path.join(HERE, ".models"))
places = geo.Places(db)
filters = Filters(db, embedder, places)
posts = Posts(db)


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
    return await bot.send_message(target, body[:4096], link_preview=False)


footers = ads.Footers()
footers_tried: set[int] = set()


async def learn_footer(chat) -> None:
    """First post from a source this run: learn its signature from recent history."""
    footers_tried.add(chat.id)
    own = getattr(chat, "username", None)
    groups: dict = {}
    async for m in client.iter_messages(chat, limit=40):
        groups.setdefault(m.grouped_id or ("s", m.id), []).append(m)
    for msgs in reversed(list(groups.values())):
        if any(m.message for m in msgs):
            footers.learn(chat.id, ads.features(msgs, own))


async def ad_verdict(chat, messages) -> "ads.Verdict | None":
    if not settings.ads_enabled:
        return None
    if not footers.known(chat.id) and chat.id not in footers_tried:
        try:
            await learn_footer(chat)
        except Exception:
            log.exception("could not learn the footer of %s", chat.id)
    feats = ads.features(messages, getattr(chat, "username", None))
    verdict = ads.check(feats, footers.footer(chat.id), settings.ads_allowed)
    footers.learn(chat.id, feats)
    return verdict if verdict.is_ad else None


async def forward(topic: Topic, chat, messages) -> int:
    """Post into the topic group *as the bot*, so it shows up unread for you.

    Your account forwards the post into a private relay channel, the bot forwards
    it from there (Telegram keeps the "Forwarded from <channel>" header), and the
    relay copy is deleted. Returns the id of the message in the topic group.
    """
    try:
        relay = settings.relay_chat
        sent = await client.forward_messages(relay, messages)
        sent = sent if isinstance(sent, list) else [sent]
        ids = [m.id for m in sent if m]
        try:
            out = await bot.forward_messages(
                topic.chat_id, ids, from_peer=await bot.get_input_entity(PeerChannel(relay)))
        finally:
            await client.delete_messages(relay, ids)
        return (out[0] if isinstance(out, list) else out).id
    except ChatForwardsRestrictedError:
        return (await copy_as_text(topic.chat_id, chat, messages)).id
    except FloodWaitError as e:
        log.warning("FloodWait %ss, retrying", e.seconds)
        await asyncio.sleep(e.seconds + 1)
        return await forward(topic, chat, messages)
    except Exception:
        log.exception("bot relay failed, forwarding from your account")
        sent = await client.forward_messages(topic.chat_id, messages)
        return (sent[0] if isinstance(sent, list) else sent).id


async def signature(messages) -> dd.Signature:
    """What the post is compared by: its cleaned text, the text's vector, the first photo's hash."""
    sig = dd.Signature(text=dd.clean_text("\n".join(m.message for m in messages if m.message)))
    try:
        sig.vector = await embedder.embed(sig.text)
    except Exception:
        log.exception("embed failed")
    photo = next((m.photo for m in messages if m.photo), None)
    if photo:
        try:
            sizes = [s for s in photo.sizes if getattr(s, "type", "") in ("m", "x", "s")]
            sig.phash = dd.phash(await client.download_media(photo, file=bytes, thumb=sizes[0] if sizes else -1))
        except Exception:
            log.exception("image hash failed")
    return sig


async def deliver(topic: Topic, chat, messages) -> None:
    if posts.seen(topic.id, chat.id, messages[0].id):
        log.info("skip replayed %s #%s", utils.get_display_name(chat), messages[0].id)
        return
    title = utils.get_display_name(chat)
    source_link = post_link(chat, messages[0].id)
    raw_text = "\n".join(m.message for m in messages if m.message)
    mode = settings.dedup_mode
    sig = dd.Signature(text="")
    match = blocked = ad = repost = None
    try:
        ad = await ad_verdict(chat, messages)
    except Exception:
        log.exception("ad check failed")
    blocked = Reason.ad(ad.summary()) if ad else None
    try:
        sig = await signature(messages)
        blocked = blocked or filters.check(raw_text, sig.vector, topic.id)
        if not blocked:
            repost = dd.text_version(posts, topic.id, chat.id, sig)
        if not blocked and not repost and mode != "off":
            match = dd.find(posts, topic.id, chat.id, sig, settings.dedup_threshold,
                               settings.dedup_recent_threshold, settings.dedup_alone)
    except Exception:
        log.exception("dedup check failed")
    fwd_id, reason = 0, None

    if blocked:
        status, reason = "filtered", blocked
    elif match and mode == "on":  # hidden; shown only in the admin's Duplicates tab
        status, reason = "dup", Reason.dup(match.source_title, match.score)
    else:
        fwd_id = await forward(topic, chat, messages)
        status = "similar" if match else "sent"
        if match:  # shadow mode: forward anyway, flag it only in the admin
            reason = Reason.similar(match.source_title, match.score)
        if repost:
            reason = reasons.PHOTO_VERSION
    score = blocked.score if blocked else match.score if match else None
    new_id = None
    try:
        new_id = posts.remember(topic.id, chat.id, title, source_link, topic.chat_id, fwd_id, sig,
                       raw_text=raw_text, status=status, reason=reason,
                       src_msgs=",".join(str(m.id) for m in messages),
                       dup_of=match.post_id if match else None, score=score,
                       ad_targets=",".join(sorted(ad.targets)) if ad else None)
    except Exception:
        log.exception("could not store the post")
    m0 = messages[0]
    if fwd_id and len(messages) == 1 and (not m0.media or isinstance(m0.media, MessageMediaWebPage)):
        bare[(chat.id, m0.id)] = (time.time(), new_id, topic.chat_id, fwd_id)
    if repost and fwd_id:
        try:
            await unforward(posts.post(repost.id))
            if new_id:
                posts.mark_replaced(repost.id, new_id)
        except Exception:
            log.exception("could not remove the post without a photo")

    await client.send_read_acknowledge(chat, max_id=max(m.id for m in messages))
    log.info("%s → %s #%s%s", title, topic.name, messages[0].id,
             f" [{status}: {reason.text}]" if reason else "")
    api.activity.append({"t": time.time(), "source": title, "topic": topic.name,
                         "status": "" if status == "sent" else status,
                         "score": score, "like": reason and reason.text})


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


# Posts forwarded without media, for a few minutes: some channels post the text first and
# attach the picture or video by editing it seconds later.
bare: dict[tuple[int, int], tuple[float, int | None, int, int]] = {}
MEDIA_EDIT_WINDOW = 10 * 60


@client.on(events.MessageEdited(func=is_source_post))
async def on_edit(event):
    now = time.time()
    for k in [k for k, v in bare.items() if now - v[0] > MEDIA_EDIT_WINDOW]:
        del bare[k]
    msg = event.message
    key = (event.chat_id, msg.id)
    if key not in bare or not msg.media or isinstance(msg.media, MessageMediaWebPage):
        return
    _, post_id, fwd_chat, old_fwd = bare.pop(key)
    topic = store.route(event.chat_id)
    if not topic:
        return
    chat = await event.get_chat()
    try:
        fwd = await forward(topic, chat, [msg])
        await unforward({"fwd_chat": fwd_chat, "fwd_msg": old_fwd, "src_msgs": str(msg.id)})
        if post_id:
            posts.set_forwarded(post_id, fwd)
        log.info("%s #%s got media by an edit: replaced the copy in %s", utils.get_display_name(chat), msg.id, topic.name)
    except Exception:
        log.exception("could not replace the post that got media by an edit")


@client.on(events.NewMessage(incoming=True, func=lambda e: e.chat_id in muted))
async def on_muted(event):
    """Muted sources: never forwarded, read the moment anything arrives."""
    await client.send_read_acknowledge(event.chat_id, max_id=event.id,
                                       clear_mentions=True, clear_reactions=True)


muted: set[int] = store.muted_ids()  # kept in sync by set_muted()


async def set_muted(entity, on: bool) -> None:
    """Mute: archive, silence, mark everything read. Unmute: back to the chat list."""
    chat_id = utils.get_peer_id(entity)
    store.set_muted(chat_id, on)
    muted.clear()
    muted.update(store.muted_ids())
    if on:
        await archive_and_mute(entity)
        await client.send_read_acknowledge(entity, clear_mentions=True, clear_reactions=True)
    else:
        await client.edit_folder(entity, 0)
        await client(UpdateNotifySettingsRequest(
            peer=InputNotifyPeer(await client.get_input_entity(entity)),
            settings=InputPeerNotifySettings(mute_until=0),
        ))


async def reforward(post: dict) -> int:
    """The app's "important, forward it" on a filtered post."""
    topic = store.topic_by_id(post["topic_id"])
    if not topic:
        raise ValueError("тему цього поста видалено")
    ids = [int(x) for x in (post["src_msgs"] or "").split(",") if x]
    if not ids:
        raise ValueError("пост збережено до оновлення, переслати не можу")
    chat = await client.get_entity(post["source_id"])
    messages = [m for m in await client.get_messages(chat, ids=ids) if m]
    if not messages:
        raise ValueError("оригінальний пост видалено")
    return await forward(topic, chat, messages)


async def unforward(post: dict) -> None:
    """Delete the bot's copy of a forwarded post (all of an album) from the topic group."""
    chat, first = post["fwd_chat"], post["fwd_msg"]
    size = max(1, len([x for x in (post["src_msgs"] or "").split(",") if x]))
    ids = [first]
    if size > 1:  # an album: the bot's copies are consecutive and share grouped_id
        msgs = await bot.get_messages(chat, ids=list(range(first, first + size)))
        head = msgs[0]
        if head and head.grouped_id:
            ids = [m.id for m in msgs if m and m.grouped_id == head.grouped_id]
    await bot.delete_messages(chat, ids)


# ---------- groups and channels ----------

async def archive_and_mute(channel: Channel) -> None:
    await client.edit_folder(channel, ARCHIVE_FOLDER)
    await client(UpdateNotifySettingsRequest(
        peer=InputNotifyPeer(await client.get_input_entity(channel)),
        settings=InputPeerNotifySettings(mute_until=MUTE_FOREVER),
    ))


async def create_group(title: str, about: str) -> int:
    result = await client(CreateChannelRequest(title=title, about=about, megagroup=True))
    chat_id = utils.get_peer_id(result.chats[0])
    await add_bot(chat_id)
    return chat_id


async def add_bot(chat_id: int) -> None:
    """Make the bot an admin of a topic group or the relay channel (idempotent)."""
    if chat_id in settings.bot_admin_in:
        return
    entity = await client.get_entity(chat_id)
    rights = (ChatAdminRights(delete_messages=True, pin_messages=True) if entity.megagroup else
              ChatAdminRights(post_messages=True, edit_messages=True, delete_messages=True))
    await client(EditAdminRequest(entity, BOT_USERNAME[0], rights, rank="агрегатор"))
    settings.mark_bot_admin_in(chat_id)
    log.info("Bot added to %s", utils.get_display_name(entity))


BOT_USERNAME: list[str] = [""]


async def ensure_relay() -> None:
    """Private channel the bot forwards from, plus the bot in every topic group."""
    if settings.relay_chat is None:
        result = await client(CreateChannelRequest(
            title=RELAY_TITLE, about="Технічний канал агрегатора, не видаляй.", broadcast=True))
        relay = result.chats[0]
        await archive_and_mute(relay)
        settings.relay_chat = utils.get_peer_id(relay)
    for chat_id in [settings.relay_chat] + [t.chat_id for t, _ in store.topics()]:
        try:
            await add_bot(chat_id)
        except Exception:
            log.exception("could not add the bot to %s", chat_id)


async def run() -> None:
    if not BOT_TOKEN:
        sys.exit("Add BOT_TOKEN=... to .env (create a bot with @BotFather).")
    await client.start()
    await bot.start(bot_token=BOT_TOKEN)
    me = await client.get_me()
    # The bot only posts: no command menu (older versions had one).
    await bot(ResetBotCommandsRequest(scope=BotCommandScopeDefault(), lang_code=""))
    bot_me = await bot.get_me()
    BOT_USERNAME[0] = bot_me.username
    await ensure_relay()
    await api.start(api.Deps(
        client=client, store=store, settings=settings, archive_and_mute=archive_and_mute,
        create_group=create_group, me=utils.get_display_name(me), bot=bot_me.username,
        set_muted=set_muted, posts=posts, filters=filters, places=places,
        reforward=reforward, unforward=unforward,
    ), api.load_token(os.path.join(HERE, ".api_token")))
    asyncio.create_task(embedder.load())
    log.info("Listening; the bot @%s posts into the groups", bot_me.username)
    await asyncio.gather(client.run_until_disconnected(), bot.run_until_disconnected())


if __name__ == "__main__":
    client.loop.run_until_complete(run())
