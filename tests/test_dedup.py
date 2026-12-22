import pytest

import dedup as dd
from conftest import TEXT, age, at_cos, remember, sig


def test_finds_the_same_news_in_another_topic(posts):
    remember(posts, topic=1, source=100)
    match = dd.find(posts, 2, 200, sig(), 0.8)
    assert match and match.kind == "text" and match.score == pytest.approx(1.0)
    assert match.source_title == "Канал 100"


def test_isolated_topic_is_compared_only_with_itself(posts):
    remember(posts, topic=1, source=100)
    assert dd.find(posts, 7, 200, sig(), 0.8, alone={7}) is None
    remember(posts, topic=7, source=300)
    assert dd.find(posts, 7, 200, sig(), 0.8, alone={7}).source_title == "Канал 300"


def test_other_topics_ignore_an_isolated_one(posts):
    remember(posts, topic=7, source=300)
    assert dd.find(posts, 1, 200, sig(), 0.8, alone={7}) is None


def test_a_source_does_not_duplicate_itself_by_text(posts):
    remember(posts, source=100)
    assert dd.find(posts, 1, 100, sig(), 0.8) is None


def test_same_picture_with_the_same_caption_from_the_same_source(posts):
    remember(posts, source=100, s=sig(phash=0b1011))
    match = dd.find(posts, 1, 100, sig(phash=0b1010), 0.8)
    assert match and match.kind == "image" and match.score == pytest.approx(1 - 1 / 64)


def test_same_picture_from_another_source(posts):
    remember(posts, source=100, s=sig("Інший підпис під тією самою картинкою, досить довгий", vector=None,
                                       phash=2**64 - 1))
    match = dd.find(posts, 1, 200, sig(vector=None, phash=2**64 - 2), 0.8)
    assert match and match.kind == "image"


def test_short_texts_are_not_compared(posts):
    remember(posts, s=sig("Коротко"), raw_text="Коротко")
    assert dd.find(posts, 1, 200, sig("Коротко"), 0.8) is None


def test_recent_posts_use_the_lower_bar(posts, db):
    pid = remember(posts, source=100)
    close = sig(vector=at_cos(0.75))
    assert dd.find(posts, 1, 200, close, 0.8, recent_threshold=0.7)
    age(db, pid, 20 * 60)
    assert dd.find(posts, 1, 200, close, 0.8, recent_threshold=0.7)
    assert dd.find(posts, 1, 200, close, 0.8, recent_threshold=0.7, recent_minutes=10) is None
    age(db, pid, 11 * 60)
    assert dd.find(posts, 1, 200, close, 0.8, recent_threshold=0.7) is None


def test_only_forwarded_posts_count_as_originals(posts):
    remember(posts, status="filtered")
    assert dd.find(posts, 1, 200, sig(), 0.8) is None


def test_old_posts_are_out_of_the_window(posts, db):
    pid = remember(posts, source=100)
    age(db, pid, dd.WINDOW + 60)
    assert dd.find(posts, 1, 200, sig(), 0.8) is None


def test_photo_version_replaces_the_text_one(posts):
    pid = remember(posts, source=100)
    assert dd.text_version(posts, 1, 100, sig(phash=42)).id == pid
    assert dd.text_version(posts, 1, 200, sig(phash=42)) is None
    assert dd.text_version(posts, 1, 100, sig()) is None  # no photo: nothing to replace


def test_clean_text_drops_links_tags_and_footers():
    raw = "Новина дня https://t.me/x/1 #війна @chan\nПідписатися на канал\nДжерело: Суспільне"
    assert dd.clean_text(raw) == "Новина дня"


def test_clean_text_keeps_news_lines_that_only_look_like_footers():
    raw = "Президент підписав закон\nЗа словами джерела в уряді, він набуде чинності"
    assert dd.clean_text(raw) == "Президент підписав закон За словами джерела в уряді, він набуде чинності"


def test_text_fixture_is_long_enough():
    assert len(dd.clean_text(TEXT)) >= dd.MIN_TEXT
