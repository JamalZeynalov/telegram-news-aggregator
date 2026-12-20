"""Shared fixtures: an in-memory database with the real schema, no Telegram, no model download."""

import numpy as np
import pytest

import database
import dedup as dd
from storage import Storage


class FakeModel:
    """Stands in for the embedding model: the same text always gets the same vector."""

    def __init__(self):
        self.vectors: dict[str, np.ndarray] = {}

    def embed(self, texts):
        for text in texts:
            yield self.vectors.get(text, unit(1.0, 0.0, 0.0))


def unit(*xs) -> np.ndarray:
    v = np.asarray(xs, dtype=np.float32)
    return v / np.linalg.norm(v)


@pytest.fixture
def store():
    return Storage(database.connect(":memory:"))


@pytest.fixture
def dedup(store):
    d = dd.Dedup(store.db, "/nonexistent")
    d.model = FakeModel()
    d.model_loaded.set()
    return d
