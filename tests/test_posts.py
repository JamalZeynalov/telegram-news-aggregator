import time

import posts as posts_module
import reasons
from conftest import age, remember, sig
from reasons import Kind, Reason


def test_seen_recognises_replayed_messages(posts):
    remember(posts, source=100, src_msgs="10,11")
    assert posts.seen(1, 100, 11)
    assert not posts.seen(1, 100, 1)


def test_old_posts_are_dropped(posts, db):
    old = remember(posts)
    age(db, old, posts_module.KEEP + 60)
    remember(posts)
    assert posts.post(old) is None


def test_reason_is_stored_as_text_kind_and_detail(posts, db):
    pid = remember(posts, status="filtered", reason=Reason.category("Тривоги", 0.9, 3))
    row = db.execute("SELECT reason, reason_kind, reason_detail, filter_cat FROM posts WHERE id=?", (pid,)).fetchone()
    assert row == ("категорія «Тривоги» (90%)", Kind.CATEGORY, "Тривоги", 3)


def test_marking_posts(posts):
    pid = remember(posts)
    posts.mark_removed(pid, None)
    assert posts.post(pid)["status"] == "filtered" and posts.post(pid)["fwd_msg"] == 0
    posts.mark_sent(pid, 77)
    assert posts.post(pid)["status"] == "sent" and posts.post(pid)["fwd_msg"] == 77
    new = remember(posts)
    posts.mark_replaced(pid, new)
    assert posts.recent()[1]["reason"] == reasons.REPLACED.text


def test_recent_posts_and_originals(posts, store):
    store.add_topic("Новини", -1001)
    original = remember(posts, topic=1)
    copy = remember(posts, topic=1, source=200, status="dup", dup_of=original)
    recent = posts.recent(1)
    assert [p["id"] for p in recent] == [copy, original]
    assert recent[0]["topic"] == "Новини"
    assert posts.originals(recent[:1])[0]["id"] == original


def test_photo_hash_round_trips_as_unsigned(posts):
    remember(posts, s=sig(phash=2**64 - 1))
    assert posts.db.execute("SELECT phash FROM posts").fetchone()[0] == -1
    assert posts.forwarded_since(0, 1, set())[0].phash == 2**64 - 1


def test_previews_and_counts(posts):
    remember(posts, topic=1)
    remember(posts, topic=7, s=sig(vector=None), status="filtered")
    assert [r[4] for r in posts.with_vectors()] == [1]
    assert len(posts.texts_in([7])) == 1 and posts.texts_in([]) == []
    assert posts.status_counts(time.time() - 60) == {"sent": 1, "filtered": 1}
