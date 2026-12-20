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

import geo
import reasons
from reasons import Reason

log = logging.getLogger("dedup")

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
WINDOW = 48 * 3600          # compare with posts from the last 48 hours
KEEP_POSTS = 7 * 24 * 3600  # the app's post list and filter previews look back a week
MIN_TEXT = 40               # shorter texts are too vague to call duplicates
MIN_LETTERS = 4             # but short ones ("🔴 ТРИВОГА!") still work for filters
IMAGE_MAX_DISTANCE = 6      # Hamming distance between 64-bit perceptual hashes
MODES = ("off", "shadow", "on")
DEFAULT_MODE = "shadow"
DEFAULT_THRESHOLD = 0.80
# Channels repost the same event within minutes, each in its own words; such pairs
# score a bit lower (0.70-0.79), so posts this close in time get their own, lower bar.
RECENT_WINDOW = 10 * 60
DEFAULT_RECENT_THRESHOLD = 0.70
DEFAULT_FILTER_THRESHOLD = 0.78  # per category; the app shows what it would stop
# A channel sometimes posts the text first and the same text with a photo a minute later:
# the photo version replaces the one already in the group.
REPOST_WINDOW = 10 * 60
REPOST_SCORE = 0.97

_URL = re.compile(r"https?://\S+|t\.me/\S+|www\.\S+")
_TAG = re.compile(r"[@#]\w+")
# A channel's call to subscribe or its "Source:" line, not news text ("Президент підписав закон" stays).
_FOOTER = re.compile(r"підпис(?:атись|атися|уйся|уйтесь|ка)|підпишись|подпис(?:аться|ывайся|ывайтесь|ка)|подпишись|"
                     r"subscribe|^\W*(?:джерело|источник)\b|наш канал|предложить новость|прислати новину", re.I)


_WORD = re.compile(r"[a-zа-яіїєґ]{5,}")


def word_stems(text: str | None) -> set[str]:
    """First five letters of each word of five or more letters ("тривога", "тривоги" -> "триво")."""
    return {w[:5] for w in _WORD.findall((text or "").lower())}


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
        self.model_loaded = asyncio.Event()  # set when loading ends, even if it failed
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
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                threshold REAL NOT NULL,
                hits INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS examples (
                id INTEGER PRIMARY KEY,
                category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
                polarity TEXT NOT NULL,      -- "block": stop posts like this; "keep": let these through
                text TEXT NOT NULL,
                vector BLOB NOT NULL,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS category_off (   -- topics where a category does not apply
                category_id INTEGER NOT NULL,
                topic_id INTEGER NOT NULL,
                PRIMARY KEY (category_id, topic_id)
            );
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
                          ("reason", "TEXT"), ("src_msgs", "TEXT"), ("filter_cat", "INTEGER"),
                          ("dup_of", "INTEGER"), ("score", "REAL"),
                          ("ad_targets", "TEXT"),  # set (maybe "") when the ad filter stopped it
                          ("reason_kind", "TEXT"), ("reason_detail", "TEXT")):
            if col not in cols:
                self.db.execute(f"ALTER TABLE posts ADD COLUMN {col} {decl}")
        self.migrate_old_filters()
        self.migrate_reason_kinds()
        self.geo = geo.Places(db)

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
        finally:
            self.model_loaded.set()

    async def embed(self, text: str) -> np.ndarray | None:
        # Right after a restart Telegram replays recent posts before the model is up:
        # wait for it, or those posts slip past the filters and dedup.
        if self.model is None and not self.model_loaded.is_set():
            try:
                await asyncio.wait_for(self.model_loaded.wait(), 180)
            except asyncio.TimeoutError:
                pass
        if self.model is None or sum(c.isalpha() for c in text) < MIN_LETTERS:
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

    def find(self, topic_id: int, source_id: int, sig: Signature, threshold: float,
             recent_threshold: float = DEFAULT_RECENT_THRESHOLD,
             alone: set[int] = frozenset()) -> Match | None:
        """The best earlier post like this one. Topics in `alone` are compared only within
        themselves; the rest are compared with each other (the same news in Новини and Fun News)."""
        if (sig.vector is None or len(sig.text) < MIN_TEXT) and sig.phash is None:
            return None
        if topic_id in alone:
            where, args = "topic_id=?", [topic_id]
        elif alone:
            where, args = f"topic_id NOT IN ({','.join('?' * len(alone))})", list(alone)
        else:
            where, args = "1", []
        rows = self.db.execute(
            f"""SELECT id, source_title, fwd_chat, fwd_msg, note_msg, vector, phash, ts, source_id, text
               FROM posts WHERE {where} AND ts>? AND status IN ('sent', 'similar')
               ORDER BY ts DESC""",
            (*args, time.time() - WINDOW),
        ).fetchall()
        now = time.time()
        best: Match | None = None
        for pid, title, fchat, fmsg, note, vec, ph, ts, src, text in rows:
            if src == source_id:
                # A channel posting the same picture again (often after deleting the first one).
                # Only with the same caption: many channels reuse one banner for different news.
                if (sig.phash is not None and ph is not None and clean_text(text or "") == sig.text
                        and hamming(sig.phash, ph & (2**64 - 1)) <= IMAGE_MAX_DISTANCE):
                    score = 1 - hamming(sig.phash, ph & (2**64 - 1)) / 64
                    if not best or score > best.score:
                        best = Match(pid, "image", score, title, fchat, fmsg, note)
                continue
            if sig.phash is not None and ph is not None:
                dist = hamming(sig.phash, ph & (2**64 - 1))
                if dist <= IMAGE_MAX_DISTANCE:
                    score = 1 - dist / 64
                    if not best or score > best.score:
                        best = Match(pid, "image", score, title, fchat, fmsg, note)
            if sig.vector is not None and vec is not None and len(sig.text) >= MIN_TEXT:
                score = float(np.frombuffer(vec, dtype=np.float32) @ sig.vector)
                bar = min(threshold, recent_threshold) if now - ts <= RECENT_WINDOW else threshold
                if score >= bar and (not best or score > best.score):
                    best = Match(pid, "text", score, title, fchat, fmsg, note)
        return best

    def photo_repost(self, topic_id: int, source_id: int, sig: Signature) -> dict | None:
        """The same channel's recent post with this text but no photo, still in the group."""
        if sig.phash is None or not sig.text:
            return None
        rows = self.db.execute(
            """SELECT id, text, vector, fwd_chat, fwd_msg, src_msgs FROM posts
               WHERE topic_id=? AND source_id=? AND ts>? AND phash IS NULL AND fwd_msg>0
               AND status IN ('sent', 'similar') ORDER BY ts DESC""",
            (topic_id, source_id, time.time() - REPOST_WINDOW),
        ).fetchall()
        for pid, text, vec, fchat, fmsg, src in rows:
            same = clean_text(text) == sig.text
            if not same and sig.vector is not None and vec is not None and len(sig.text) >= MIN_TEXT:
                same = float(np.frombuffer(vec, dtype=np.float32) @ sig.vector) >= REPOST_SCORE
            if same:
                return {"id": pid, "fwd_chat": fchat, "fwd_msg": fmsg, "src_msgs": src}
        return None

    def mark_replaced(self, post_id: int, new_id: int) -> None:
        self.db.execute("""UPDATE posts SET status='dup', dup_of=?, score=?, fwd_msg=0 WHERE id=?""",
                        (new_id, reasons.REPLACED.score, post_id))
        self._set_reason(post_id, reasons.REPLACED)

    def seen(self, topic_id: int, source_id: int, msg_id: int) -> bool:
        """Already handled this message (Telegram replays updates after a reconnect)."""
        return self.db.execute(
            """SELECT 1 FROM posts WHERE topic_id=? AND source_id=? AND ts>?
               AND ',' || src_msgs || ',' LIKE ? LIMIT 1""",
            (topic_id, source_id, time.time() - WINDOW, f"%,{msg_id},%"),
        ).fetchone() is not None

    def remember(self, topic_id: int, source_id: int, source_title: str, source_link: str,
                 fwd_chat: int, fwd_msg: int, sig: Signature, raw_text: str = "",
                 status: str = "sent", reason: Reason | None = None,
                 src_msgs: str = "", dup_of: int | None = None, score: float | None = None,
                 ad_targets: str | None = None) -> int:
        # SQLite INTEGER is signed 64-bit: store the hash as signed.
        ph = None if sig.phash is None else (sig.phash - 2**64 if sig.phash >= 2**63 else sig.phash)
        cur = self.db.execute(
            """INSERT INTO posts (topic_id, ts, source_id, source_title, source_link,
                                  fwd_chat, fwd_msg, vector, phash, text, status, reason, reason_kind,
                                  reason_detail, src_msgs, filter_cat, dup_of, score, ad_targets)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (topic_id, time.time(), source_id, source_title, source_link, fwd_chat, fwd_msg,
             None if sig.vector is None else sig.vector.tobytes(), ph, raw_text[:4096], status,
             reason and reason.text, reason and reason.kind.value, reason and reason.detail,
             src_msgs, reason and reason.category_id, dup_of, score, ad_targets),
        )
        self.db.execute("DELETE FROM posts WHERE ts<?", (time.time() - KEEP_POSTS,))
        self.db.commit()
        return cur.lastrowid

    def set_note(self, post_id: int, note_msg: int) -> None:
        self.db.execute("UPDATE posts SET note_msg=? WHERE id=?", (note_msg, post_id))
        self.db.commit()

    # ---------- filters: never forward posts like these ----------
    #
    # Keywords: plain substring match.
    # Categories ("Тривоги", "Зниклі люди"): learned from your examples. A post is
    # stopped when its closest "block" example is at least the category's threshold
    # AND closer than its closest "keep" example, so marking a wrongly stopped post
    # as important teaches the category where the line is.

    def keywords(self) -> list[dict]:
        return [{"id": i, "label": lb, "hits": h} for i, lb, h in self.db.execute(
            "SELECT id, label, hits FROM filters WHERE kind='keyword' ORDER BY label")]

    def add_keyword(self, word: str) -> int:
        word = word.strip().lower()
        if len(word) < 3:
            raise ValueError("ключове слово має бути від 3 символів")
        cur = self.db.execute("INSERT INTO filters (kind, label, created) VALUES ('keyword', ?, ?)",
                              (word, time.time()))
        self.db.commit()
        return cur.lastrowid

    def delete_keyword(self, filter_id: int) -> None:
        self.db.execute("DELETE FROM filters WHERE id=?", (filter_id,))
        self.db.commit()

    def categories(self) -> list[dict]:
        cats = {i: {"id": i, "name": n, "threshold": t, "hits": h, "examples": [], "off_topics": []}
                for i, n, t, h in self.db.execute(
                    "SELECT id, name, threshold, hits FROM categories ORDER BY name")}
        for cid, tid in self.db.execute("SELECT category_id, topic_id FROM category_off"):
            if cid in cats:
                cats[cid]["off_topics"].append(tid)
        for eid, cid, pol, text in self.db.execute(
                "SELECT id, category_id, polarity, text FROM examples ORDER BY created"):
            if cid in cats:
                cats[cid]["examples"].append({"id": eid, "polarity": pol, "text": text[:300]})
        return list(cats.values())

    def category_id(self, name: str) -> int:
        name = name.strip()
        if not name:
            raise ValueError("назва категорії порожня")
        row = self.db.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()
        if row:
            return row[0]
        cur = self.db.execute("INSERT INTO categories (name, threshold, created) VALUES (?, ?, ?)",
                              (name, DEFAULT_FILTER_THRESHOLD, time.time()))
        self.db.commit()
        return cur.lastrowid

    def update_category(self, cid: int, name: str | None = None, threshold: float | None = None) -> None:
        if name:
            self.db.execute("UPDATE categories SET name=? WHERE id=?", (name.strip(), cid))
        if threshold is not None:
            self.db.execute("UPDATE categories SET threshold=? WHERE id=?",
                            (min(0.97, max(0.4, threshold)), cid))
        self.db.commit()

    def set_category_topic(self, cid: int, topic_id: int, on: bool) -> None:
        if on:
            self.db.execute("DELETE FROM category_off WHERE category_id=? AND topic_id=?", (cid, topic_id))
        else:
            self.db.execute("INSERT OR IGNORE INTO category_off VALUES (?, ?)", (cid, topic_id))
        self.db.commit()

    def _off(self) -> set[tuple[int, int]]:
        return set(self.db.execute("SELECT category_id, topic_id FROM category_off").fetchall())

    def delete_category(self, cid: int) -> None:
        self.db.execute("DELETE FROM category_off WHERE category_id=?", (cid,))
        self.db.execute("DELETE FROM examples WHERE category_id=?", (cid,))
        self.db.execute("DELETE FROM categories WHERE id=?", (cid,))
        self.db.commit()

    async def add_example(self, cid: int, polarity: str, text: str) -> int:
        vec = await self.embed(clean_text(text))
        if vec is None:
            raise ValueError("текст закороткий або модель ще не завантажилась")
        cur = self.db.execute(
            "INSERT INTO examples (category_id, polarity, text, vector, created) VALUES (?, ?, ?, ?, ?)",
            (cid, "keep" if polarity == "keep" else "block", text.strip()[:1500], vec.tobytes(),
             time.time()))
        self.db.commit()
        return cur.lastrowid

    def delete_example(self, eid: int) -> None:
        self.db.execute("DELETE FROM examples WHERE id=?", (eid,))
        self.db.commit()

    def _category_vectors(self) -> dict[int, tuple[str, float, np.ndarray | None, np.ndarray | None]]:
        rows = self.db.execute(
            """SELECT c.id, c.name, c.threshold, e.polarity, e.vector, e.text
               FROM categories c JOIN examples e ON e.category_id = c.id""").fetchall()
        acc: dict[int, dict] = {}
        for cid, name, thr, pol, vec, text in rows:
            a = acc.setdefault(cid, {"name": name, "thr": thr, "block": [], "keep": [], "words": []})
            a[pol].append(np.frombuffer(vec, dtype=np.float32))
            if pol == "block":
                a["words"].append(word_stems(text))
        return {cid: (a["name"], a["thr"],
                      (np.stack(a["block"]), a["words"]) if a["block"] else None,
                      np.stack(a["keep"]) if a["keep"] else None) for cid, a in acc.items()}

    @staticmethod
    def _score(vec: np.ndarray, block, keep, words: set[str]) -> tuple[float, float]:
        """Best block and keep similarity. A block example counts only if the post shares a word
        with it: the model rates any two short phrases as close ("Вайбовий вечірній Київ" vs
        "Повітряна тривога в Києві"), a shared word keeps that from stopping posts."""
        pos = -1.0
        if block is not None:
            mat, stems = block
            sims = mat @ vec
            pos = max((float(x) for x, st in zip(sims, stems) if st & words), default=-1.0)
        neg = float((keep @ vec).max()) if keep is not None else -1.0
        return pos, neg

    def check_filters(self, raw_text: str, sig: Signature,
                      topic_id: int | None = None) -> Reason | None:
        """Why the post must not be forwarded, or None."""
        low = (raw_text or "").lower()
        for fid, label in self.db.execute("SELECT id, label FROM filters WHERE kind='keyword'").fetchall():
            if label in low:
                self.db.execute("UPDATE filters SET hits = hits + 1 WHERE id=?", (fid,))
                self.db.commit()
                return Reason.keyword(label)
        place = self.geo.check(raw_text, topic_id)
        if place:
            return Reason.place(place)
        if sig.vector is None:
            return None
        best = None
        off = self._off()
        for cid, (name, thr, block, keep) in self._category_vectors().items():
            if (cid, topic_id) in off:
                continue
            pos, neg = self._score(sig.vector, block, keep, word_stems(raw_text))
            if pos >= thr and pos > neg and (best is None or pos > best.score):
                best = Reason.category(name, pos, cid)
        if best:
            self.db.execute("UPDATE categories SET hits = hits + 1 WHERE id=?", (best.category_id,))
            self.db.commit()
        return best

    def preview(self, cid: int, threshold: float | None = None, limit: int = 300) -> list[dict]:
        """Recent posts this category would stop (at `threshold`), best match first."""
        cat = self._category_vectors().get(cid)
        if not cat:
            return []
        name, thr, block, keep = cat
        thr = cat[1] if threshold is None else threshold
        out = []
        off = {t for c, t in self._off() if c == cid}
        for pid, src, text, vec, tid in self.db.execute(
                "SELECT id, source_title, text, vector, topic_id FROM posts WHERE vector IS NOT NULL "
                "ORDER BY ts DESC LIMIT ?", (limit,)):
            if tid in off:
                continue
            pos, neg = self._score(np.frombuffer(vec, dtype=np.float32), block, keep, word_stems(text))
            if pos >= thr - 0.1:  # show near-misses too, so you can see where the line is
                out.append({"id": pid, "source": src, "text": (text or "")[:200],
                            "score": round(pos, 3), "stopped": pos >= thr and pos > neg,
                            "kept_by_example": pos >= thr and pos <= neg})
        return sorted(out, key=lambda r: -r["score"])[:40]

    def recent_posts(self, topic_id: int | None = None, limit: int = 300) -> list[dict]:
        rows = self.db.execute(
            """SELECT p.id, p.ts, p.topic_id, t.name, p.source_title, p.source_link, p.fwd_chat,
                      p.fwd_msg, p.text, p.status, p.reason, p.filter_cat, p.dup_of, p.score, p.ad_targets
               FROM posts p LEFT JOIN topics t ON t.id = p.topic_id
               WHERE (? IS NULL OR p.topic_id = ?)
               ORDER BY p.ts DESC LIMIT ?""", (topic_id, topic_id, limit)).fetchall()
        return [{"id": i, "t": ts, "topic_id": tid, "topic": tn, "source": src, "source_link": sl,
                 "group_chat": fc, "group_msg": fm, "text": tx or "", "status": st, "reason": rs,
                 "filter_cat": fcat, "dup_of": dof, "score": sc, "ad": ad is not None}
                for i, ts, tid, tn, src, sl, fc, fm, tx, st, rs, fcat, dof, sc, ad in rows]

    def originals(self, posts: list[dict]) -> list[dict]:
        """Originals of these duplicates that sit in another topic (or are older than the list)."""
        have = {p["id"] for p in posts}
        want = sorted({p["dup_of"] for p in posts if p["dup_of"] and p["dup_of"] not in have})
        if not want:
            return []
        rows = self.db.execute(
            f"""SELECT p.id, p.ts, p.topic_id, t.name, p.source_title, p.source_link, p.fwd_chat, p.fwd_msg, p.text
                FROM posts p LEFT JOIN topics t ON t.id = p.topic_id WHERE p.id IN ({','.join('?' * len(want))})""",
            want).fetchall()
        return [{"id": i, "t": ts, "topic_id": tid, "topic": tn, "source": src, "source_link": sl,
                 "group_chat": fc, "group_msg": fm, "text": tx or ""}
                for i, ts, tid, tn, src, sl, fc, fm, tx in rows]

    def post(self, post_id: int) -> dict | None:
        row = self.db.execute(
            """SELECT text, topic_id, source_id, src_msgs, filter_cat, ad_targets, status, fwd_chat, fwd_msg
               FROM posts WHERE id=?""", (post_id,)).fetchone()
        if not row:
            return None
        return dict(zip(("text", "topic_id", "source_id", "src_msgs", "filter_cat", "ad_targets",
                         "status", "fwd_chat", "fwd_msg"), row))

    def mark_removed(self, post_id: int, category_id: int | None) -> None:
        """You said "not this" about a forwarded post: its copy left the group."""
        self.db.execute("UPDATE posts SET status='filtered', filter_cat=?, fwd_msg=0 WHERE id=?",
                        (category_id, post_id))
        self._set_reason(post_id, reasons.REMOVED)

    def set_forwarded(self, post_id: int, fwd_msg: int) -> None:
        """The group copy was replaced (the source edited media into the post)."""
        self.db.execute("UPDATE posts SET fwd_msg=? WHERE id=?", (fwd_msg, post_id))
        self.db.commit()

    def mark_sent(self, post_id: int, fwd_msg: int) -> None:
        self.db.execute("UPDATE posts SET status='sent', fwd_msg=? WHERE id=?", (fwd_msg, post_id))
        self._set_reason(post_id, reasons.RELEASED)

    def _set_reason(self, post_id: int, reason: Reason) -> None:
        self.db.execute("UPDATE posts SET reason=?, reason_kind=?, reason_detail=? WHERE id=?",
                        (reason.text, reason.kind.value, reason.detail, post_id))
        self.db.commit()

    def migrate_reason_kinds(self) -> None:
        """Posts stored before reason_kind existed: read the kind back from the reason text."""
        rows = self.db.execute(
            "SELECT id, reason FROM posts WHERE reason IS NOT NULL AND reason_kind IS NULL").fetchall()
        for pid, text in rows:
            if parsed := reasons.parse_legacy(text):
                self.db.execute("UPDATE posts SET reason_kind=?, reason_detail=? WHERE id=?",
                                (parsed[0].value, parsed[1], pid))
        self.db.commit()

    def migrate_old_filters(self) -> None:
        """The first version stored semantic filters next to keywords: move them into a category."""
        old = self.db.execute("SELECT id, label, vector FROM filters WHERE kind='semantic'").fetchall()
        if not old:
            return
        cid = self.category_id("Зниклі люди")
        self.update_category(cid, threshold=0.55)
        for fid, label, vec in old:
            self.db.execute(
                "INSERT INTO examples (category_id, polarity, text, vector, created) VALUES (?, 'block', ?, ?, ?)",
                (cid, label, vec, time.time()))
            self.db.execute("DELETE FROM filters WHERE id=?", (fid,))
        self.db.commit()
