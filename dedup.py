"""Duplicate detection: is a new post the same news as an earlier one? Logic only, no I/O.

Text: each post becomes a vector (embedder.py). A new post is a duplicate when its cosine
similarity to a post from *another* source over the last WINDOW hours reaches the threshold.

Images: a perceptual hash of the first photo catches the same meme reposted with
another caption or re-compressed.

Modes (setting "dedup_mode"):
    off     forward everything
    shadow  forward everything, flag suspected duplicates in the admin
    on      skip duplicates, list them under the first post instead
"""

import io
import re
import time
from dataclasses import dataclass
from typing import Protocol

import numpy as np

WINDOW = 48 * 3600          # compare with posts from the last 48 hours
MIN_TEXT = 40               # shorter texts are too vague to call duplicates
IMAGE_MAX_DISTANCE = 6      # Hamming distance between 64-bit perceptual hashes
MODES = ("off", "shadow", "on")
DEFAULT_MODE = "shadow"
DEFAULT_THRESHOLD = 0.80
# Channels repost the same event within half an hour, each in its own words; such pairs
# score a bit lower (0.70-0.83), so posts this close in time get their own, lower bar.
DEFAULT_RECENT_MINUTES = 30
DEFAULT_RECENT_THRESHOLD = 0.70
# A channel sometimes posts the text first and the same text with a photo a minute later:
# the photo version replaces the one already in the group.
REPOST_WINDOW = 10 * 60
REPOST_SCORE = 0.97

_URL = re.compile(r"https?://\S+|t\.me/\S+|www\.\S+")
_TAG = re.compile(r"[@#]\w+")
# A channel's call to subscribe or its "Source:" line, not news text ("Президент підписав закон" stays).
_FOOTER = re.compile(r"підпис(?:атись|атися|уйся|уйтесь|ка)|підпишись|подпис(?:аться|ывайся|ывайтесь|ка)|подпишись|"
                     r"subscribe|^\W*(?:джерело|источник)\b|наш канал|предложить новость|прислати новину", re.I)


def clean_text(text: str) -> str:
    """Drop links, @mentions, #tags and typical channel footers."""
    lines = [ln for ln in (text or "").splitlines() if not _FOOTER.search(ln)]
    text = _TAG.sub(" ", _URL.sub(" ", "\n".join(lines)))
    return re.sub(r"\s+", " ", text).strip()


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def phash(image: bytes) -> int:
    """64-bit perceptual hash of a picture."""
    import imagehash
    from PIL import Image
    return int(str(imagehash.phash(Image.open(io.BytesIO(image)))), 16)


@dataclass
class Signature:
    """What a post is compared by."""
    text: str
    vector: np.ndarray | None = None
    phash: int | None = None


@dataclass
class Earlier:
    """An earlier post a new one may repeat."""
    id: int
    source_id: int
    source_title: str
    ts: float
    text: str
    vector: np.ndarray | None
    phash: int | None


@dataclass
class Match:
    post_id: int
    kind: str            # "text" | "image"
    score: float         # cosine for text, 1 - distance/64 for images
    source_title: str


class History(Protocol):
    """Where earlier posts come from (posts.Posts)."""

    def forwarded_since(self, since: float, topic_id: int, alone: set[int]) -> list[Earlier]: ...

    def without_photo_since(self, since: float, topic_id: int, source_id: int) -> list[Earlier]: ...


def find(history: History, topic_id: int, source_id: int, sig: Signature, threshold: float,
         recent_threshold: float = DEFAULT_RECENT_THRESHOLD, alone: set[int] = frozenset(),
         recent_minutes: int = DEFAULT_RECENT_MINUTES) -> Match | None:
    """The best earlier post like this one. Topics in `alone` are compared only within
    themselves; the rest are compared with each other (the same news in Новини and Fun News)."""
    if (sig.vector is None or len(sig.text) < MIN_TEXT) and sig.phash is None:
        return None
    now = time.time()
    recent_since = now - recent_minutes * 60
    best: Match | None = None
    for e in history.forwarded_since(now - WINDOW, topic_id, alone):
        bar = min(threshold, recent_threshold) if e.ts >= recent_since else threshold
        for m in _matches(e, source_id, sig, bar):
            if not best or m.score > best.score:
                best = m
    return best


def _matches(e: Earlier, source_id: int, sig: Signature, bar: float):
    image = sig.phash is not None and e.phash is not None and hamming(sig.phash, e.phash) <= IMAGE_MAX_DISTANCE
    if e.source_id == source_id:
        # A channel posting the same picture again (often after deleting the first one).
        # Only with the same caption: many channels reuse one banner for different news.
        if image and clean_text(e.text) == sig.text:
            yield Match(e.id, "image", 1 - hamming(sig.phash, e.phash) / 64, e.source_title)
        return
    if image:
        yield Match(e.id, "image", 1 - hamming(sig.phash, e.phash) / 64, e.source_title)
    if sig.vector is not None and e.vector is not None and len(sig.text) >= MIN_TEXT:
        score = float(e.vector @ sig.vector)
        if score >= bar:
            yield Match(e.id, "text", score, e.source_title)


def text_version(history: History, topic_id: int, source_id: int, sig: Signature) -> Earlier | None:
    """The same channel's recent post with this text but no photo, still in the group."""
    if sig.phash is None or not sig.text:
        return None
    for e in history.without_photo_since(time.time() - REPOST_WINDOW, topic_id, source_id):
        if clean_text(e.text) == sig.text:
            return e
        if sig.vector is not None and e.vector is not None and len(sig.text) >= MIN_TEXT \
                and float(e.vector @ sig.vector) >= REPOST_SCORE:
            return e
    return None
