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
