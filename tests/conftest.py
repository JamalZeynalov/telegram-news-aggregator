"""Shared fixtures: an in-memory database with the real schema, no Telegram, no model download."""

import math

import numpy as np
import pytest

import database
import dedup as dd
import geo
from embedder import Embedder
from filters import Filters
from posts import Posts
from storage import Storage

TEXT = "Уряд ухвалив закон про нові правила мобілізації та бронювання працівників"


def unit(*xs) -> np.ndarray:
    v = np.asarray(xs, dtype=np.float32)
    return v / np.linalg.norm(v)


V = unit(1.0, 0.0, 0.0)


def at_cos(c: float) -> np.ndarray:
    """A unit vector whose cosine with V is c."""
    return unit(c, math.sqrt(1 - c * c), 0.0)


def sig(text=TEXT, vector=V, phash=None) -> dd.Signature:
    return dd.Signature(text=dd.clean_text(text), vector=vector, phash=phash)


def remember(posts: Posts, topic=1, source=100, s=None, **kw) -> int:
    return posts.remember(topic, source, f"Канал {source}", f"https://t.me/c{source}/1", -1001, 5,
                          s or sig(), raw_text=kw.pop("raw_text", TEXT), **kw)


def age(db, post_id, seconds):
    db.execute("UPDATE posts SET ts = ts - ? WHERE id=?", (seconds, post_id))


class FakeModel:
    """Stands in for the embedding model: a text gets the vector set for it, V otherwise."""

    def __init__(self):
        self.vectors: dict[str, np.ndarray] = {}

    def embed(self, texts):
        for text in texts:
            yield self.vectors.get(text, V)


@pytest.fixture
def db():
    return database.connect(":memory:")


@pytest.fixture
def store(db):
    return Storage(db)


@pytest.fixture
def embedder():
    e = Embedder("/nonexistent")
    e.model = FakeModel()
    e.loaded.set()
    return e


@pytest.fixture
def places(db):
    return geo.Places(db)


@pytest.fixture
def filters(db, embedder, places):
    return Filters(db, embedder, places)


@pytest.fixture
def posts(db):
    return Posts(db)


@pytest.fixture
def settings(store):
    from settings import Settings
    return Settings(store)


class FakeMessage:
    """Just what delivery and the ad check read from a Telegram message."""

    def __init__(self, msg_id: int, text: str = "", photo: bool = False):
        self.id, self.message, self.photo = msg_id, text, photo
        self.media = photo or None
        self.buttons = None
        self.grouped_id = None

    def get_entities_text(self):
        return []


def incoming(source=100, msg_ids=(1,), text=TEXT, photo=False, bare=None, date=0.0):
    from delivery import Incoming
    messages = [FakeMessage(i, text if n == 0 else "", photo) for n, i in enumerate(msg_ids)]
    return Incoming(source_id=source, title=f"Канал {source}", username=f"chan{source}",
                    link=f"https://t.me/chan{source}/{msg_ids[0]}", msg_ids=list(msg_ids), text=text,
                    bare=(len(msg_ids) == 1 and not photo) if bare is None else bare,
                    messages=messages, chat=object(), date=date)


class FakeTelegram:
    """Records what would be said to Telegram."""

    def __init__(self):
        self.forwarded: list[tuple[int, int]] = []   # (group, first message id)
        self.removed: list[tuple[int, int, int]] = []  # (group, copy id, size)
        self.read: list[int] = []
        self.photos: dict[int, bytes] = {}           # first message id -> picture
        self.stored: dict[tuple[int, tuple], object] = {}
        self.channel: list = []                      # what recent() finds in a channel
        self.next_id = 500

    async def forward(self, chat_id, post):
        self.next_id += 1
        self.forwarded.append((chat_id, post.msg_ids[0]))
        return self.next_id

    async def unforward(self, chat_id, msg_id, size=1):
        self.removed.append((chat_id, msg_id, size))

    async def photo(self, post):
        return self.photos.get(post.msg_ids[0])

    async def history(self, post):
        return []

    async def recent(self, chat_id, since):
        return [p for p in self.channel if p.date >= since]

    async def mark_read(self, post):
        self.read.append(post.msg_ids[-1])

    async def fetch(self, source_id, msg_ids):
        return incoming(source=source_id, msg_ids=tuple(msg_ids))

    async def text_of(self, link):
        return "Повітряна тривога в області"


@pytest.fixture
def telegram():
    return FakeTelegram()
