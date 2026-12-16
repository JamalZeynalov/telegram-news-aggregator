"""Semantic duplicate detection, fully local and free.

Text: a multilingual sentence-embedding model (fastembed/ONNX, ~220 MB, downloaded
once into .models/) turns each post into a vector. A new post is a duplicate when
its cosine similarity to a post from *another* source in the same topic over the
last WINDOW hours reaches the threshold.

Images: a perceptual hash of the first photo catches the same meme reposted with
another caption or re-compressed.

Modes (setting "dedup_mode"):
    off     forward everything
    shadow  forward everything, reply "🔁 схоже на …" under suspected duplicates
    on      skip duplicates, list them under the first post instead
"""

import asyncio
import io
import logging
import re
import sqlite3
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("dedup")

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
WINDOW = 48 * 3600          # compare with posts from the last 48 hours
MIN_TEXT = 40               # shorter texts are too vague to compare
IMAGE_MAX_DISTANCE = 6      # Hamming distance between 64-bit perceptual hashes
MODES = ("off", "shadow", "on")
DEFAULT_MODE = "shadow"
DEFAULT_THRESHOLD = 0.80
DEFAULT_FILTER_THRESHOLD = 0.55  # topics like "missing person" vary a lot in wording

_URL = re.compile(r"https?://\S+|t\.me/\S+|www\.\S+")
_TAG = re.compile(r"[@#]\w+")
_FOOTER = re.compile(r"підпис|подпис|subscribe|джерело|источник|наш канал|предложить новость|прислати новину", re.I)


def clean_text(text: str) -> str:
    """Drop links, @mentions, #tags and typical channel footers."""
    lines = [ln for ln in (text or "").splitlines() if not _FOOTER.search(ln)]
    text = _TAG.sub(" ", _URL.sub(" ", "\n".join(lines)))
    return re.sub(r"\s+", " ", text).strip()


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


@dataclass
class Signature:
    text: str
    vector: np.ndarray | None = None
    phash: int | None = None


@dataclass
class Match:
    post_id: int
    kind: str            # "text" | "image"
    score: float         # cosine for text, 1 - distance/64 for images
    source_title: str
    fwd_chat: int
    fwd_msg: int
    note_msg: int | None


class Dedup:
    def __init__(self, db: sqlite3.Connection, models_dir: str):
        self.db = db
        self.models_dir = models_dir
        self.model = None
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY,
                topic_id INTEGER NOT NULL,
                ts REAL NOT NULL,
                source_id INTEGER NOT NULL,
                source_title TEXT NOT NULL,
                source_link TEXT NOT NULL,
                fwd_chat INTEGER NOT NULL,
                fwd_msg INTEGER NOT NULL,
                note_msg INTEGER,
                vector BLOB,
                phash INTEGER
            );
            CREATE INDEX IF NOT EXISTS posts_topic_ts ON posts(topic_id, ts);
            CREATE TABLE IF NOT EXISTS filters (
                id INTEGER PRIMARY KEY,
                kind TEXT NOT NULL,          -- "semantic" | "keyword"
                label TEXT NOT NULL,         -- keyword, or the start of the example post
                vector BLOB,
                created REAL NOT NULL,
                hits INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(posts)")}
        for col, decl in (("text", "TEXT"), ("status", "TEXT NOT NULL DEFAULT 'sent'"),
                          ("reason", "TEXT")):
            if col not in cols:
                self.db.execute(f"ALTER TABLE posts ADD COLUMN {col} {decl}")

    # ---------- model ----------

    async def load_model(self) -> None:
        """Load in a thread: the first run downloads the model (~1 min)."""
        def load():
            from fastembed import TextEmbedding
            return TextEmbedding(MODEL, cache_dir=self.models_dir)
        try:
            self.model = await asyncio.get_running_loop().run_in_executor(None, load)
            log.info("Dedup model ready")
        except Exception:
            log.exception("Dedup model failed to load; text dedup disabled")

    async def embed(self, text: str) -> np.ndarray | None:
        if self.model is None or len(text) < MIN_TEXT:
            return None
        vec = await asyncio.get_running_loop().run_in_executor(
            None, lambda: next(iter(self.model.embed([text[:2000]]))))
        vec = np.asarray(vec, dtype=np.float32)
        return vec / (np.linalg.norm(vec) or 1.0)

    # ---------- signature of a post ----------

    async def signature(self, client, messages) -> Signature:
        text = clean_text("\n".join(m.message for m in messages if m.message))
        sig = Signature(text=text)
        try:
            sig.vector = await self.embed(text)
        except Exception:
            log.exception("embed failed")
        photo = next((m.photo for m in messages if m.photo), None)
        if photo:
            try:
                sig.phash = await self._phash(client, photo)
            except Exception:
                log.exception("image hash failed")
        return sig

    @staticmethod
    async def _phash(client, photo) -> int:
        import imagehash
        from PIL import Image
        sizes = [s for s in photo.sizes if getattr(s, "type", "") in ("m", "x", "s")]
        data = await client.download_media(photo, file=bytes, thumb=sizes[0] if sizes else -1)
        return int(str(imagehash.phash(Image.open(io.BytesIO(data)))), 16)

    # ---------- lookup / remember ----------

    def find(self, topic_id: int, source_id: int, sig: Signature, threshold: float) -> Match | None:
        if sig.vector is None and sig.phash is None:
            return None
        rows = self.db.execute(
            """SELECT id, source_title, fwd_chat, fwd_msg, note_msg, vector, phash
               FROM posts WHERE topic_id=? AND source_id<>? AND ts>? AND status IN ('sent', 'similar')
               ORDER BY ts DESC""",
            (topic_id, source_id, time.time() - WINDOW),
        ).fetchall()
        best: Match | None = None
        for pid, title, fchat, fmsg, note, vec, ph in rows:
            if sig.phash is not None and ph is not None:
                dist = hamming(sig.phash, ph & (2**64 - 1))
                if dist <= IMAGE_MAX_DISTANCE:
                    score = 1 - dist / 64
                    if not best or score > best.score:
                        best = Match(pid, "image", score, title, fchat, fmsg, note)
            if sig.vector is not None and vec is not None:
                score = float(np.frombuffer(vec, dtype=np.float32) @ sig.vector)
                if score >= threshold and (not best or score > best.score):
                    best = Match(pid, "text", score, title, fchat, fmsg, note)
        return best

    def remember(self, topic_id: int, source_id: int, source_title: str, source_link: str,
                 fwd_chat: int, fwd_msg: int, sig: Signature, raw_text: str = "",
                 status: str = "sent", reason: str | None = None) -> None:
        # SQLite INTEGER is signed 64-bit: store the hash as signed.
        ph = None if sig.phash is None else (sig.phash - 2**64 if sig.phash >= 2**63 else sig.phash)
        self.db.execute(
            """INSERT INTO posts (topic_id, ts, source_id, source_title, source_link,
                                  fwd_chat, fwd_msg, vector, phash, text, status, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (topic_id, time.time(), source_id, source_title, source_link, fwd_chat, fwd_msg,
             None if sig.vector is None else sig.vector.tobytes(), ph, raw_text[:1500],
             status, reason),
        )
        self.db.execute("DELETE FROM posts WHERE ts<?", (time.time() - WINDOW,))
        self.db.commit()

    def set_note(self, post_id: int, note_msg: int) -> None:
        self.db.execute("UPDATE posts SET note_msg=? WHERE id=?", (note_msg, post_id))
        self.db.commit()

    # ---------- filters: never forward posts like these ----------

    def filters(self) -> list[dict]:
        return [{"id": i, "kind": k, "label": lb, "created": c, "hits": h}
                for i, k, lb, c, h in self.db.execute(
                    "SELECT id, kind, label, created, hits FROM filters ORDER BY created DESC")]

    def has_filters(self) -> bool:
        return self.db.execute("SELECT 1 FROM filters LIMIT 1").fetchone() is not None

    async def add_semantic(self, text: str) -> int:
        vec = await self.embed(clean_text(text))
        if vec is None:
            raise ValueError("текст закороткий або модель ще не завантажилась")
        label = re.sub(r"\s+", " ", text).strip()[:120]
        return self._add("semantic", label, vec.tobytes())

    def add_keyword(self, word: str) -> int:
        word = word.strip().lower()
        if len(word) < 3:
            raise ValueError("ключове слово має бути від 3 символів")
        return self._add("keyword", word, None)

    def _add(self, kind: str, label: str, vector: bytes | None) -> int:
        cur = self.db.execute("INSERT INTO filters (kind, label, vector, created) VALUES (?, ?, ?, ?)",
                              (kind, label, vector, time.time()))
        self.db.commit()
        return cur.lastrowid

    def delete_filter(self, filter_id: int) -> None:
        self.db.execute("DELETE FROM filters WHERE id=?", (filter_id,))
        self.db.commit()

    def check_filters(self, raw_text: str, sig: Signature, threshold: float) -> tuple[str, float] | None:
        """(reason, score) when the post matches a filter."""
        low = (raw_text or "").lower()
        for fid, kind, label, vec in self.db.execute("SELECT id, kind, label, vector FROM filters"):
            if kind == "keyword":
                hit, score = label in low, 1.0
            elif sig.vector is not None and vec is not None:
                score = float(np.frombuffer(vec, dtype=np.float32) @ sig.vector)
                hit = score >= threshold
            else:
                continue
            if hit:
                self.db.execute("UPDATE filters SET hits = hits + 1 WHERE id=?", (fid,))
                self.db.commit()
                return (f"«{label[:40]}»" if kind == "keyword" else f"схоже на «{label[:40]}…»"), score
        return None

    def recent_posts(self, limit: int = 150) -> list[dict]:
        rows = self.db.execute(
            """SELECT p.id, p.ts, t.name, p.source_title, p.source_link, p.fwd_chat, p.fwd_msg,
                      p.text, p.status, p.reason
               FROM posts p LEFT JOIN topics t ON t.id = p.topic_id
               ORDER BY p.ts DESC LIMIT ?""", (limit,)).fetchall()
        return [{"id": i, "t": ts, "topic": tn, "source": src, "source_link": sl,
                 "group_chat": fc, "group_msg": fm, "text": tx or "", "status": st, "reason": rs}
                for i, ts, tn, src, sl, fc, fm, tx, st, rs in rows]

    def post_text(self, post_id: int) -> str | None:
        row = self.db.execute("SELECT text FROM posts WHERE id=?", (post_id,)).fetchone()
        return row[0] if row else None
