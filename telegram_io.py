"""Everything said to Telegram. Your account reads the channels and manages the groups;
your bot posts into the groups, so new posts show up unread for you."""

import asyncio
import base64
import io
import logging
import re
import time
from dataclasses import dataclass

from PIL import Image
from telethon import TelegramClient, utils
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError
from telethon.tl.functions.account import UpdateNotifySettingsRequest
from telethon.tl.functions.bots import ResetBotCommandsRequest
from telethon.tl.functions.channels import (
    CreateChannelRequest, EditAdminRequest, EditPhotoRequest, JoinChannelRequest,
)
from telethon.tl.types import (
    BotCommandScopeDefault, Channel, ChatAdminRights, InputChatUploadedPhoto, InputNotifyPeer,
    InputPeerNotifySettings, MessageActionChatEditPhoto, MessageMediaWebPage, PeerChannel,
)

from delivery import Incoming
from settings import Settings

log = logging.getLogger("telegram")

MUTE_FOREVER = 2**31 - 1
ARCHIVE_FOLDER = 1
RELAY_TITLE = "Агрегатор · буфер"
DIALOGS_TTL = 60   # seconds the dialog list is cached
HISTORY = 40       # recent messages a source's footer is learned from
RECENT = 50        # newest messages of a channel looked through for posts live updates missed
PHOTO_SIDE = 640
ALBUM_QUIET = 2.0  # seconds without a new part before an album counts as complete


def post_link(chat, msg_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{msg_id}"
    return f"https://t.me/c/{chat.id}/{msg_id}"


def has_media(messages) -> bool:
    """A picture, video or file; a link preview doesn't count."""
    return any(m.media and not isinstance(m.media, MessageMediaWebPage) for m in messages)


def square_jpeg(image: bytes) -> bytes:
    """Telegram shows a group's picture as a circle: crop to a centred square."""
    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
    except Exception:
        raise ValueError("це не картинка")
    side = min(img.size)
    img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                    (img.width + side) // 2, (img.height + side) // 2)).resize((PHOTO_SIDE, PHOTO_SIDE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


@dataclass
class _Album:
    parts: dict          # message id -> message
    last: float          # when the latest part came, by the loop's clock


class Albums:
    """Telegram sends an album as one message per photo, sometimes seconds apart:
    the parts are put back together here, so the album is handled as one post."""

    def __init__(self, quiet: float = ALBUM_QUIET):
        self.quiet = quiet
        self._open: dict[tuple[int, int], _Album] = {}  # (chat, grouped_id) -> parts so far

    async def collect(self, chat_id: int, message) -> list | None:
        """Every part of the album, oldest first, to the call that brought its first part, once no
        new part came for `quiet` seconds. The calls that bring the other parts get None."""
        loop = asyncio.get_running_loop()
        key = (chat_id, message.grouped_id)
        album = self._open.get(key)
        if album:
            album.parts[message.id] = message
            album.last = loop.time()
            return None
        album = self._open[key] = _Album({message.id: message}, loop.time())
        try:
            while (left := album.last + self.quiet - loop.time()) > 0:
                await asyncio.sleep(left)
        finally:
            del self._open[key]
        return [album.parts[i] for i in sorted(album.parts)]


class Telegram:
    def __init__(self, client: TelegramClient, bot: TelegramClient, settings: Settings):
        self.client = client
        self.bot = bot
        self.settings = settings
        self.bot_username = ""
        self._dialogs: list[dict] = []
        self._dialogs_at = 0.0
        self._photos: dict[int, str | None] = {}  # chat_id -> data URL, so the page doesn't refetch

    async def start(self, bot_token: str, group_ids: list[int]) -> str:
        """Sign in both, check the bot can post everywhere. Returns your name."""
        await self.client.start()
        await self.bot.start(bot_token=bot_token)
        me = await self.client.get_me()
        # The bot only posts: no command menu (older versions had one).
        await self.bot(ResetBotCommandsRequest(scope=BotCommandScopeDefault(), lang_code=""))
        self.bot_username = (await self.bot.get_me()).username
        await self._ensure_relay(group_ids)
        return utils.get_display_name(me)

    def is_connected(self) -> bool:
        return self.client.is_connected()

    # ---------- posts ----------

    @staticmethod
    def incoming(chat, messages) -> Incoming:
        return Incoming(
            source_id=chat.id, title=utils.get_display_name(chat),
            username=getattr(chat, "username", None), link=post_link(chat, messages[0].id),
            msg_ids=[m.id for m in messages], text="\n".join(m.message for m in messages if m.message),
            bare=len(messages) == 1 and not has_media(messages), messages=messages, chat=chat,
            date=messages[0].date.timestamp() if getattr(messages[0], "date", None) else 0.0)

    async def forward(self, chat_id: int, post: Incoming) -> int:
        """Post into a group *as the bot*. Returns the id of the copy in the group.

        Your account forwards the post into a private relay channel, the bot forwards
        it from there (Telegram keeps the "Forwarded from <channel>" header), and the
        relay copy is deleted.
        """
        try:
            relay = self.settings.relay_chat
            sent = await self.client.forward_messages(relay, post.messages)
            sent = sent if isinstance(sent, list) else [sent]
            ids = [m.id for m in sent if m]
            try:
                out = await self.bot.forward_messages(
                    chat_id, ids, from_peer=await self.bot.get_input_entity(PeerChannel(relay)))
            finally:
                await self.client.delete_messages(relay, ids)
            return (out[0] if isinstance(out, list) else out).id
        except ChatForwardsRestrictedError:
            return (await self._copy_as_text(chat_id, post)).id
        except FloodWaitError as e:
            log.warning("FloodWait %ss, retrying", e.seconds)
            await asyncio.sleep(e.seconds + 1)
            return await self.forward(chat_id, post)
        except Exception:
            log.exception("bot relay failed, forwarding from your account")
            sent = await self.client.forward_messages(chat_id, post.messages)
            return (sent[0] if isinstance(sent, list) else sent).id

    async def _copy_as_text(self, chat_id: int, post: Incoming):
        """For channels that forbid forwarding: the text and a link to the original."""
        text = next((m.message for m in post.messages if m.message), "")
        body = f"📰 {post.title}\n\n{text}\n\n{post.link}" if text else f"📰 {post.title}\n{post.link}"
        return await self.bot.send_message(chat_id, body[:4096], link_preview=False)

    async def unforward(self, chat_id: int, msg_id: int, size: int = 1) -> None:
        """Delete the bot's copy of a post (all of an album) from a group."""
        ids = [msg_id]
        if size > 1:  # an album: the bot's copies are consecutive and share grouped_id
            msgs = await self.bot.get_messages(chat_id, ids=list(range(msg_id, msg_id + size)))
            head = msgs[0]
            if head and head.grouped_id:
                ids = [m.id for m in msgs if m and m.grouped_id == head.grouped_id]
        await self.bot.delete_messages(chat_id, ids)

    async def fetch(self, source_id: int, msg_ids: list[int]) -> Incoming:
        """A stored post, read again from its channel."""
        chat = await self.client.get_entity(source_id)
        messages = [m for m in await self.client.get_messages(chat, ids=msg_ids) if m]
        if not messages:
            raise ValueError("оригінальний пост видалено")
        return self.incoming(chat, messages)

    async def photo(self, post: Incoming) -> bytes | None:
        """A small copy of the post's first photo."""
        photo = next((m.photo for m in post.messages if m.photo), None)
        if not photo:
            return None
        sizes = [s for s in photo.sizes if getattr(s, "type", "") in ("m", "x", "s")]
        return await self.client.download_media(photo, file=bytes, thumb=sizes[0] if sizes else -1)

    async def recent(self, chat_id: int, since: float) -> list[Incoming]:
        """A routed channel's posts since `since` (a Unix time), oldest first; an album is one post."""
        chat = await self.client.get_entity(chat_id)
        groups: dict = {}
        async for m in self.client.iter_messages(chat, limit=RECENT):
            if m.date.timestamp() < since:
                break
            if m.out or m.action:  # yours, or a service message (pinned, new title)
                continue
            groups.setdefault(m.grouped_id or ("s", m.id), []).append(m)
        return [self.incoming(chat, sorted(g, key=lambda m: m.id)) for g in reversed(groups.values())]

    async def history(self, post: Incoming) -> list[list]:
        """The source's recent posts, oldest first; an album is one post."""
        groups: dict = {}
        async for m in self.client.iter_messages(post.chat, limit=HISTORY):
            groups.setdefault(m.grouped_id or ("s", m.id), []).append(m)
        return list(reversed(list(groups.values())))

    async def mark_read(self, post: Incoming) -> None:
        await self.client.send_read_acknowledge(post.chat, max_id=max(post.msg_ids))

    async def text_of(self, link: str) -> str:
        """The text of the post a t.me link points to."""
        m = re.search(r"t\.me/(?:c/(\d+)|([A-Za-z0-9_]{4,}))/(?:\d+/)?(\d+)", link)
        if not m:
            raise ValueError("це не посилання на пост у Telegram")
        chat = int(f"-100{m[1]}") if m[1] else m[2]
        msg = await self.client.get_messages(chat, ids=int(m[3]))
        if not msg or not msg.message:
            raise ValueError("у цьому пості немає тексту")
        return msg.message

    # ---------- your channels and groups ----------

    async def dialogs(self, refresh: bool, exclude: set[int]) -> list[dict]:
        """Channels, groups and bots you're in, except `exclude` (the aggregator's own chats)."""
        if refresh or time.time() - self._dialogs_at > DIALOGS_TTL:
            self._dialogs = [
                {
                    "id": dlg.id,
                    "title": dlg.name,
                    "kind": "bot" if dlg.is_user else
                            "channel" if dlg.is_channel and not dlg.is_group else "group",
                    "username": getattr(dlg.entity, "username", None),
                    "archived": bool(dlg.archived),
                }
                async for dlg in self.client.iter_dialogs()
                if (dlg.is_channel or dlg.is_group or getattr(dlg.entity, "bot", False))
                # a basic group upgraded to a supergroup stays behind as a dead copy
                and not getattr(dlg.entity, "migrated_to", None)
                and not getattr(dlg.entity, "deactivated", False)
                and getattr(dlg.entity, "username", None) != self.bot_username
            ]
            self._dialogs_at = time.time()
        return [d for d in self._dialogs if d["id"] not in exclude]

    def _set_archived(self, chat_id: int, on: bool) -> None:
        for d in self._dialogs:
            if d["id"] == chat_id:
                d["archived"] = on

    async def _join(self, chat_id: int):
        entity = await self.client.get_entity(chat_id)
        if isinstance(entity, Channel) and entity.left:
            await self.client(JoinChannelRequest(entity))
        return entity

    async def follow(self, chat_id: int) -> str:
        """A source routed to a group: join it if needed, archive and mute it. Returns its title."""
        entity = await self._join(chat_id)
        await self._archive_and_mute(entity)
        self._set_archived(chat_id, True)
        return utils.get_display_name(entity)

    async def set_muted(self, chat_id: int, on: bool) -> None:
        """Mute: archive, silence, mark everything read. Unmute: back to the chat list."""
        entity = await self._join(chat_id) if on else await self.client.get_entity(chat_id)
        if on:
            await self._archive_and_mute(entity)
            await self.client.send_read_acknowledge(entity, clear_mentions=True, clear_reactions=True)
        else:
            await self.client.edit_folder(entity, 0)
            await self._notify(entity, mute_until=0)
        self._set_archived(chat_id, on)

    async def read_all(self, chat_id: int, max_id: int) -> None:
        await self.client.send_read_acknowledge(chat_id, max_id=max_id, clear_mentions=True, clear_reactions=True)

    async def leave(self, chat_id: int) -> None:
        await self.client.delete_dialog(await self.client.get_entity(chat_id))
        self._dialogs = [d for d in self._dialogs if d["id"] != chat_id]

    async def _archive_and_mute(self, entity) -> None:
        await self.client.edit_folder(entity, ARCHIVE_FOLDER)
        await self._notify(entity, mute_until=MUTE_FOREVER)

    async def _notify(self, entity, mute_until: int) -> None:
        await self.client(UpdateNotifySettingsRequest(
            peer=InputNotifyPeer(await self.client.get_input_entity(entity)),
            settings=InputPeerNotifySettings(mute_until=mute_until),
        ))

    async def create_group(self, title: str, about: str) -> int:
        result = await self.client(CreateChannelRequest(title=title, about=about, megagroup=True))
        chat_id = utils.get_peer_id(result.chats[0])
        await self._add_bot(chat_id)
        return chat_id

    async def group_photo(self, chat_id: int) -> str | None:
        """The group's picture as a data URL."""
        if chat_id not in self._photos:
            data = await self.client.download_profile_photo(chat_id, file=bytes)
            self._photos[chat_id] = data_url(data) if data else None
        return self._photos[chat_id]

    async def set_group_photo(self, chat_id: int, image: bytes) -> str:
        jpeg = square_jpeg(image)
        file = await self.client.upload_file(jpeg, file_name="photo.jpg")
        updates = await self.client(EditPhotoRequest(chat_id, InputChatUploadedPhoto(file)))
        # Drop the "photo changed" service message so the group stays news-only.
        notices = [m.id for m in getattr(updates, "updates", [])
                   for m in [getattr(m, "message", None)]
                   if m is not None and isinstance(getattr(m, "action", None), MessageActionChatEditPhoto)]
        if notices:
            await self.client.delete_messages(chat_id, notices)
        self._photos[chat_id] = data_url(jpeg)
        return self._photos[chat_id]

    # ---------- the bot ----------

    async def _add_bot(self, chat_id: int) -> None:
        """Make the bot an admin of a topic group or the relay channel (idempotent)."""
        if chat_id in self.settings.bot_admin_in:
            return
        entity = await self.client.get_entity(chat_id)
        rights = (ChatAdminRights(delete_messages=True, pin_messages=True) if entity.megagroup else
                  ChatAdminRights(post_messages=True, edit_messages=True, delete_messages=True))
        await self.client(EditAdminRequest(entity, self.bot_username, rights, rank="агрегатор"))
        self.settings.mark_bot_admin_in(chat_id)
        log.info("Bot added to %s", utils.get_display_name(entity))

    async def _ensure_relay(self, group_ids: list[int]) -> None:
        """The private channel the bot forwards from, and the bot in it and in every group."""
        if self.settings.relay_chat is None:
            result = await self.client(CreateChannelRequest(
                title=RELAY_TITLE, about="Технічний канал агрегатора, не видаляй.", broadcast=True))
            relay = result.chats[0]
            await self._archive_and_mute(relay)
            self.settings.relay_chat = utils.get_peer_id(relay)
        for chat_id in [self.settings.relay_chat] + group_ids:
            try:
                await self._add_bot(chat_id)
            except Exception:
                log.exception("could not add the bot to %s", chat_id)
