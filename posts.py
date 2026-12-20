"""Posts of the last week, forwarded or not: what the admin lists and what duplicates are compared with."""

import sqlite3
import time

import numpy as np

import dedup
import reasons
from dedup import Earlier, Signature
from reasons import Reason

KEEP = 7 * 24 * 3600  # the app's post list and filter previews look back a week
_U64 = 2**64


def _vector(blob: bytes | None) -> np.ndarray | None:
    return None if blob is None else np.frombuffer(blob, dtype=np.float32)


def _earlier(row) -> Earlier:
    pid, source_id, title, ts, text, vec, ph = row
    # SQLite INTEGER is signed 64-bit: hashes are stored signed.
    return Earlier(pid, source_id, title, ts, text or "", _vector(vec), None if ph is None else ph % _U64)


class Posts:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    # ---------- writing ----------

    def remember(self, topic_id: int, source_id: int, source_title: str, source_link: str,
                 fwd_chat: int, fwd_msg: int, sig: Signature, raw_text: str = "",
                 status: str = "sent", reason: Reason | None = None,
                 src_msgs: str = "", dup_of: int | None = None, score: float | None = None,
                 ad_targets: str | None = None) -> int:
        ph = None if sig.phash is None else (sig.phash - _U64 if sig.phash >= 2**63 else sig.phash)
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
        self.db.execute("DELETE FROM posts WHERE ts<?", (time.time() - KEEP,))
        self.db.commit()
        return cur.lastrowid

    def mark_removed(self, post_id: int, category_id: int | None) -> None:
        """You said "not this" about a forwarded post: its copy left the group."""
        self.db.execute("UPDATE posts SET status='filtered', filter_cat=?, fwd_msg=0 WHERE id=?",
                        (category_id, post_id))
        self._set_reason(post_id, reasons.REMOVED)

    def mark_sent(self, post_id: int, fwd_msg: int) -> None:
        """You forwarded a stopped post."""
        self.db.execute("UPDATE posts SET status='sent', fwd_msg=? WHERE id=?", (fwd_msg, post_id))
        self._set_reason(post_id, reasons.RELEASED)

    def mark_replaced(self, post_id: int, new_id: int) -> None:
        """The same post came again with a photo; that one is in the group now."""
        self.db.execute("UPDATE posts SET status='dup', dup_of=?, score=?, fwd_msg=0 WHERE id=?",
                        (new_id, reasons.REPLACED.score, post_id))
        self._set_reason(post_id, reasons.REPLACED)

    def set_forwarded(self, post_id: int, fwd_msg: int) -> None:
        """The group copy was replaced (the source edited media into the post)."""
        self.db.execute("UPDATE posts SET fwd_msg=? WHERE id=?", (fwd_msg, post_id))
        self.db.commit()

    def _set_reason(self, post_id: int, reason: Reason) -> None:
        self.db.execute("UPDATE posts SET reason=?, reason_kind=?, reason_detail=? WHERE id=?",
                        (reason.text, reason.kind.value, reason.detail, post_id))
        self.db.commit()

    # ---------- history for duplicates (dedup.History) ----------

    def forwarded_since(self, since: float, topic_id: int, alone: set[int]) -> list[Earlier]:
        if topic_id in alone:
            where, args = "topic_id=?", [topic_id]
        elif alone:
            where, args = f"topic_id NOT IN ({','.join('?' * len(alone))})", list(alone)
        else:
            where, args = "1", []
        rows = self.db.execute(
            f"""SELECT id, source_id, source_title, ts, text, vector, phash FROM posts
                WHERE {where} AND ts>? AND status IN ('sent', 'similar') ORDER BY ts DESC""",
            (*args, since)).fetchall()
        return [_earlier(r) for r in rows]

    def without_photo_since(self, since: float, topic_id: int, source_id: int) -> list[Earlier]:
        rows = self.db.execute(
            """SELECT id, source_id, source_title, ts, text, vector, phash FROM posts
               WHERE topic_id=? AND source_id=? AND ts>? AND phash IS NULL AND fwd_msg>0
               AND status IN ('sent', 'similar') ORDER BY ts DESC""",
            (topic_id, source_id, since)).fetchall()
        return [_earlier(r) for r in rows]

    def seen(self, topic_id: int, source_id: int, msg_id: int) -> bool:
        """Already handled this message (Telegram replays updates after a reconnect)."""
        return self.db.execute(
            """SELECT 1 FROM posts WHERE topic_id=? AND source_id=? AND ts>?
               AND ',' || src_msgs || ',' LIKE ? LIMIT 1""",
            (topic_id, source_id, time.time() - dedup.WINDOW, f"%,{msg_id},%"),
        ).fetchone() is not None

    def first_handled(self, topic_id: int, source_id: int) -> float | None:
        """When the oldest post still kept from this source in this topic was handled."""
        return self.db.execute(
            "SELECT MIN(ts) FROM posts WHERE topic_id=? AND source_id=?", (topic_id, source_id)).fetchone()[0]

    # ---------- reading for the admin ----------

    def post(self, post_id: int) -> dict | None:
        row = self.db.execute(
            """SELECT text, topic_id, source_id, src_msgs, filter_cat, ad_targets, status, fwd_chat, fwd_msg
               FROM posts WHERE id=?""", (post_id,)).fetchone()
        if not row:
            return None
        return dict(zip(("text", "topic_id", "source_id", "src_msgs", "filter_cat", "ad_targets",
                         "status", "fwd_chat", "fwd_msg"), row))

    def recent(self, topic_id: int | None = None, limit: int = 300) -> list[dict]:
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

    def with_vectors(self, limit: int = 300) -> list[tuple[int, str, str, np.ndarray, int]]:
        """(id, source, text, vector, topic id) of the latest posts: what a category preview checks."""
        return [(i, src, text, _vector(vec), tid) for i, src, text, vec, tid in self.db.execute(
            "SELECT id, source_title, text, vector, topic_id FROM posts WHERE vector IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?", (limit,))]

    def texts_in(self, topic_ids: list[int], limit: int = 400) -> list[tuple[int, str, str]]:
        """(id, source, text) of the latest posts in these topics: what the location preview checks."""
        if not topic_ids:
            return []
        return self.db.execute(
            f"SELECT id, source_title, text FROM posts WHERE topic_id IN ({','.join('?' * len(topic_ids))}) "
            "ORDER BY ts DESC LIMIT ?", (*topic_ids, limit)).fetchall()

    def status_counts(self, since: float) -> dict[str, int]:
        return dict(self.db.execute(
            "SELECT status, COUNT(*) FROM posts WHERE ts>=? GROUP BY status", (since,)).fetchall())
