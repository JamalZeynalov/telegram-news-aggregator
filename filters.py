"""Filters: never forward posts like these.

Keywords: plain substring match.
Places: geo.py.
Categories ("Тривоги", "Зниклі люди"): learned from your examples. A post is stopped when
its closest "block" example is at least the category's threshold AND closer than its
closest "keep" example, so marking a wrongly stopped post as important teaches the
category where the line is.
"""

import re
import sqlite3
import time

import numpy as np

import geo
from dedup import clean_text
from embedder import Embedder
from reasons import Reason

DEFAULT_THRESHOLD = 0.78  # per category; the app shows what it would stop
MIN_KEYWORD = 3
_WORD = re.compile(r"[a-zа-яіїєґ]{5,}")


def word_stems(text: str | None) -> set[str]:
    """First five letters of each word of five or more letters ("тривога", "тривоги" -> "триво")."""
    return {w[:5] for w in _WORD.findall((text or "").lower())}


def score(vec: np.ndarray, block, keep, words: set[str]) -> tuple[float, float]:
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


class Filters:
    def __init__(self, db: sqlite3.Connection, embedder: Embedder, places: geo.Places):
        self.db = db
        self.embedder = embedder
        self.places = places

    def check(self, raw_text: str, vector: np.ndarray | None, topic_id: int | None = None) -> Reason | None:
        """Why the post must not be forwarded, or None."""
        low = (raw_text or "").lower()
        for fid, label in self.db.execute("SELECT id, label FROM filters WHERE kind='keyword'").fetchall():
            if label in low:
                self._hit("filters", fid)
                return Reason.keyword(label)
        place = self.places.check(raw_text, topic_id)
        if place:
            return Reason.place(place)
        if vector is None:
            return None
        best = None
        off = self._off()
        for cid, (name, thr, block, keep) in self._category_vectors().items():
            if (cid, topic_id) in off:
                continue
            pos, neg = score(vector, block, keep, word_stems(raw_text))
            if pos >= thr and pos > neg and (best is None or pos > best.score):
                best = Reason.category(name, pos, cid)
        if best:
            self._hit("categories", best.category_id)
        return best

    def _hit(self, table: str, row_id: int) -> None:
        self.db.execute(f"UPDATE {table} SET hits = hits + 1 WHERE id=?", (row_id,))
        self.db.commit()

    # ---------- keywords ----------

    def keywords(self) -> list[dict]:
        return [{"id": i, "label": lb, "hits": h} for i, lb, h in self.db.execute(
            "SELECT id, label, hits FROM filters WHERE kind='keyword' ORDER BY label")]

    def add_keyword(self, word: str) -> int:
        word = word.strip().lower()
        if len(word) < MIN_KEYWORD:
            raise ValueError("ключове слово має бути від 3 символів")
        cur = self.db.execute("INSERT INTO filters (kind, label, created) VALUES ('keyword', ?, ?)",
                              (word, time.time()))
        self.db.commit()
        return cur.lastrowid

    def delete_keyword(self, filter_id: int) -> None:
        self.db.execute("DELETE FROM filters WHERE id=?", (filter_id,))
        self.db.commit()

    # ---------- categories ----------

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
        """The category with this name, created if there is none."""
        name = name.strip()
        if not name:
            raise ValueError("назва категорії порожня")
        row = self.db.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()
        if row:
            return row[0]
        cur = self.db.execute("INSERT INTO categories (name, threshold, created) VALUES (?, ?, ?)",
                              (name, DEFAULT_THRESHOLD, time.time()))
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

    def delete_category(self, cid: int) -> None:
        self.db.execute("DELETE FROM category_off WHERE category_id=?", (cid,))
        self.db.execute("DELETE FROM examples WHERE category_id=?", (cid,))
        self.db.execute("DELETE FROM categories WHERE id=?", (cid,))
        self.db.commit()

    async def add_example(self, cid: int, polarity: str, text: str) -> int:
        vec = await self.embedder.embed(clean_text(text))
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

    def preview(self, cid: int, posts: list[tuple[int, str, str, np.ndarray, int]],
                threshold: float | None = None) -> list[dict]:
        """Which of these posts (posts.Posts.with_vectors) the category would stop, best match first."""
        cat = self._category_vectors().get(cid)
        if not cat:
            return []
        _, thr, block, keep = cat
        thr = thr if threshold is None else threshold
        off = {t for c, t in self._off() if c == cid}
        out = []
        for pid, src, text, vec, tid in posts:
            if tid in off:
                continue
            pos, neg = score(vec, block, keep, word_stems(text))
            if pos >= thr - 0.1:  # show near-misses too, so you can see where the line is
                out.append({"id": pid, "source": src, "text": (text or "")[:200],
                            "score": round(pos, 3), "stopped": pos >= thr and pos > neg,
                            "kept_by_example": pos >= thr and pos <= neg})
        return sorted(out, key=lambda r: -r["score"])[:40]

    def _off(self) -> set[tuple[int, int]]:
        return set(self.db.execute("SELECT category_id, topic_id FROM category_off").fetchall())

    def _category_vectors(self) -> dict[int, tuple[str, float, tuple | None, np.ndarray | None]]:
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
