"""Telegram's real update dispatch (Telethon, offline) into the handlers aggregator.listen() wires."""

import asyncio
import datetime

from telethon import TelegramClient, types, utils
from telethon.sessions import MemorySession

import aggregator
from storage import Topic
from telegram_io import Albums, Telegram

CHANNEL = types.Channel(id=1149657308, title="Канал", photo=types.ChatPhotoEmpty(), date=None,
                        access_hash=1, broadcast=True, username="chan")


class Routes:
    def route(self, chat_id):
        return Topic(1, "Новини", -1001) if chat_id == utils.get_peer_id(CHANNEL) else None

    def muted_ids(self):
        return frozenset()


class Delivery:
    def __init__(self):
        self.posts = []

    async def deliver(self, topic, post):
        self.posts.append(post.msg_ids)

    def awaits_media(self, source_id, msg_id):
        return False


def update(msg_id, grouped_id=None, delay=0.0):
    msg = types.Message(id=msg_id, peer_id=types.PeerChannel(CHANNEL.id), date=datetime.datetime.now(),
                        message="Текст" if msg_id == 1 else "", grouped_id=grouped_id, out=False, post=True)
    u = types.UpdateNewChannelMessage(message=msg, pts=msg_id, pts_count=1)
    u._entities = {utils.get_peer_id(CHANNEL): CHANNEL}
    return u, delay


def dispatch(updates, monkeypatch) -> list:
    """Each update in its own task, as Telethon does, `delay` seconds after the start."""
    monkeypatch.setattr(aggregator, "Albums", lambda: Albums(0.1))
    delivery = Delivery()

    async def run():
        client = TelegramClient(MemorySession(), 1, "x")
        client._mb_entity_cache.self_id = 42  # signed in, as far as dispatch is concerned
        aggregator.listen(client, Routes(), Telegram.__new__(Telegram), delivery)

        async def one(u, delay):
            await asyncio.sleep(delay)
            await client._dispatch_update(u)
        await asyncio.gather(*(one(u, d) for u, d in updates))
    asyncio.run(run())
    return delivery.posts


def test_a_post_is_delivered(monkeypatch):
    assert dispatch([update(1)], monkeypatch) == [[1]]


def test_an_album_whose_parts_come_apart_is_one_post(monkeypatch):
    """Telethon's own Album event drops an album whose parts come over 0.5 s apart."""
    got = dispatch([update(1, 77), update(2, 77, delay=0.06), update(3, 77, delay=0.12)], monkeypatch)
    assert got == [[1, 2, 3]]
