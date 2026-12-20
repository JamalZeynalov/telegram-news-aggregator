import asyncio
import math
import time

import numpy as np
import pytest

import dedup as dd
from conftest import unit

TEXT = "Уряд ухвалив закон про нові правила мобілізації та бронювання працівників"
V = unit(1.0, 0.0, 0.0)


def sig(text=TEXT, vector=V, phash=None):
    return dd.Signature(text=dd.clean_text(text), vector=vector, phash=phash)


def at_cos(c: float) -> np.ndarray:
    """A unit vector whose cosine with V is c."""
    return unit(c, math.sqrt(1 - c * c), 0.0)


def remember(d, topic=1, source=100, s=None, **kw):
    return d.remember(topic, source, f"Канал {source}", f"https://t.me/c{source}/1", -1001, 5,
                      s or sig(), raw_text=kw.pop("raw_text", TEXT), **kw)


def age(d, post_id, seconds):
    d.db.execute("UPDATE posts SET ts = ts - ? WHERE id=?", (seconds, post_id))


# ---------- duplicates ----------

def test_finds_the_same_news_in_another_topic(dedup):
    remember(dedup, topic=1, source=100)
    match = dedup.find(2, 200, sig(), 0.8)
    assert match and match.kind == "text" and match.score == pytest.approx(1.0)


def test_isolated_topic_is_compared_only_with_itself(dedup):
    remember(dedup, topic=1, source=100)
    assert dedup.find(7, 200, sig(), 0.8, alone={7}) is None
    remember(dedup, topic=7, source=300)
    assert dedup.find(7, 200, sig(), 0.8, alone={7}).source_title == "Канал 300"


def test_other_topics_ignore_an_isolated_one(dedup):
    remember(dedup, topic=7, source=300)
    assert dedup.find(1, 200, sig(), 0.8, alone={7}) is None


def test_a_source_does_not_duplicate_itself_by_text(dedup):
    remember(dedup, source=100)
    assert dedup.find(1, 100, sig(), 0.8) is None


def test_same_picture_with_the_same_caption_from_the_same_source(dedup):
    remember(dedup, source=100, s=sig(phash=0b1011))
    match = dedup.find(1, 100, sig(phash=0b1010), 0.8)
    assert match and match.kind == "image"


def test_short_texts_are_not_compared(dedup):
    remember(dedup, s=sig("Коротко"), raw_text="Коротко")
    assert dedup.find(1, 200, sig("Коротко"), 0.8) is None


def test_recent_posts_use_the_lower_bar(dedup):
    pid = remember(dedup, source=100)
    close = sig(vector=at_cos(0.75))
    assert dedup.find(1, 200, close, 0.8, recent_threshold=0.7)
    age(dedup, pid, dd.RECENT_WINDOW + 60)
    assert dedup.find(1, 200, close, 0.8, recent_threshold=0.7) is None


def test_only_forwarded_posts_count_as_originals(dedup):
    remember(dedup, status="filtered")
    assert dedup.find(1, 200, sig(), 0.8) is None


def test_photo_version_replaces_the_text_one(dedup):
    pid = remember(dedup, source=100)
    assert dedup.photo_repost(1, 100, sig(phash=42))["id"] == pid
    assert dedup.photo_repost(1, 200, sig(phash=42)) is None


def test_seen_recognises_replayed_messages(dedup):
    remember(dedup, source=100, src_msgs="10,11")
    assert dedup.seen(1, 100, 11)
    assert not dedup.seen(1, 100, 1)


def test_old_posts_are_dropped(dedup):
    old = remember(dedup)
    age(dedup, old, dd.KEEP_POSTS + 60)
    remember(dedup)
    assert dedup.post(old) is None


# ---------- filters ----------

def test_keyword_stops_a_post(dedup):
    dedup.add_keyword("Казино")
    reason, score, cat = dedup.check_filters("Нове онлайн-казино відкрилось", sig())
    assert (reason, score, cat) == ("ключове слово «казино»", 1.0, None)


def test_short_keyword_is_rejected(dedup):
    with pytest.raises(ValueError):
        dedup.add_keyword("ab")


def example(d, cid, polarity, text):
    asyncio.run(d.add_example(cid, polarity, text))


@pytest.fixture
def alerts(dedup):
    cid = dedup.category_id("Тривоги")
    dedup.model.vectors[dd.clean_text("Повітряна тривога в області")] = V
    dedup.model.vectors[dd.clean_text("Відбій тривоги в області")] = at_cos(0.95)
    return cid


def test_category_stops_posts_like_its_examples(dedup, alerts):
    example(dedup, alerts, "block", "Повітряна тривога в області")
    reason, score, cat = dedup.check_filters("Повітряна тривога в Києві", sig(vector=V))
    assert cat == alerts and reason.startswith("категорія «Тривоги»")


def test_a_shared_word_is_required(dedup, alerts):
    example(dedup, alerts, "block", "Повітряна тривога в області")
    assert dedup.check_filters("Вечірній Київ", sig(vector=V)) is None


def test_keep_example_closer_than_block_lets_a_post_through(dedup, alerts):
    example(dedup, alerts, "block", "Відбій тривоги в області")
    example(dedup, alerts, "keep", "Повітряна тривога в області")
    assert dedup.check_filters("Повітряна тривога в області", sig(vector=V)) is None


def test_category_switched_off_in_a_topic(dedup, alerts):
    example(dedup, alerts, "block", "Повітряна тривога в області")
    dedup.set_category_topic(alerts, 3, on=False)
    assert dedup.check_filters("Повітряна тривога в області", sig(vector=V), topic_id=3) is None
    assert dedup.check_filters("Повітряна тривога в області", sig(vector=V), topic_id=1)


def test_clean_text_drops_links_tags_and_footers():
    raw = "Новина дня https://t.me/x/1 #війна @chan\nПідписатися на канал\nДжерело: Суспільне"
    assert dd.clean_text(raw) == "Новина дня"


def test_clean_text_keeps_news_lines_that_only_look_like_footers():
    raw = "Президент підписав закон\nЗа словами джерела в уряді, він набуде чинності"
    assert dd.clean_text(raw) == "Президент підписав закон За словами джерела в уряді, він набуде чинності"


def test_marking_posts(dedup):
    pid = remember(dedup)
    dedup.mark_removed(pid, None)
    assert dedup.post(pid)["status"] == "filtered" and dedup.post(pid)["fwd_msg"] == 0
    dedup.mark_sent(pid, 77)
    assert dedup.post(pid)["status"] == "sent" and dedup.post(pid)["fwd_msg"] == 77


def test_recent_posts_and_originals(dedup, store):
    store.add_topic("Новини", -1001)
    original = remember(dedup, topic=1)
    copy = remember(dedup, topic=1, source=200, status="dup", dup_of=original)
    posts = dedup.recent_posts(1)
    assert [p["id"] for p in posts] == [copy, original]
    assert posts[0]["topic"] == "Новини"
    assert dedup.originals(posts[:1])[0]["id"] == original


def test_remember_keeps_a_negative_phash(dedup):
    remember(dedup, s=sig(phash=2**64 - 1))
    stored = dedup.db.execute("SELECT phash FROM posts").fetchone()[0]
    assert stored == -1


def test_timestamps_are_recent(dedup):
    pid = remember(dedup)
    ts = dedup.db.execute("SELECT ts FROM posts WHERE id=?", (pid,)).fetchone()[0]
    assert abs(ts - time.time()) < 5
