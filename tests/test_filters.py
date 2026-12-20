import asyncio

import pytest

import dedup as dd
from conftest import V, at_cos, remember, sig
from reasons import Reason

ALERT = "Повітряна тривога в області"
ALL_CLEAR = "Відбій тривоги в області"


def example(filters, cid, polarity, text):
    return asyncio.run(filters.add_example(cid, polarity, text))


@pytest.fixture
def alerts(filters, embedder):
    embedder.model.vectors[dd.clean_text(ALERT)] = V
    embedder.model.vectors[dd.clean_text(ALL_CLEAR)] = at_cos(0.95)
    return filters.category_id("Тривоги")


def test_keyword_stops_a_post(filters):
    filters.add_keyword("Казино")
    assert filters.check("Нове онлайн-казино відкрилось", V) == Reason.keyword("казино")
    assert filters.keywords()[0]["hits"] == 1


def test_short_keyword_is_rejected(filters):
    with pytest.raises(ValueError):
        filters.add_keyword("ab")


def test_place_stops_a_post_in_its_topic(filters, places):
    places.set_topic(7, True)
    assert filters.check("Вибухи в Харкові", None, topic_id=7) == Reason.place("Харківщина")
    assert filters.check("Вибухи в Харкові", None, topic_id=1) is None


def test_category_stops_posts_like_its_examples(filters, alerts):
    example(filters, alerts, "block", ALERT)
    reason = filters.check("Повітряна тривога в Києві", V)
    assert reason.category_id == alerts and reason.text == "категорія «Тривоги» (100%)"
    assert filters.categories()[0]["hits"] == 1


def test_a_shared_word_is_required(filters, alerts):
    example(filters, alerts, "block", ALERT)
    assert filters.check("Вечірній Київ", V) is None


def test_keep_example_closer_than_block_lets_a_post_through(filters, alerts):
    example(filters, alerts, "block", ALL_CLEAR)
    example(filters, alerts, "keep", ALERT)
    assert filters.check(ALERT, V) is None


def test_category_switched_off_in_a_topic(filters, alerts):
    example(filters, alerts, "block", ALERT)
    filters.set_category_topic(alerts, 3, on=False)
    assert filters.check(ALERT, V, topic_id=3) is None
    assert filters.check(ALERT, V, topic_id=1)


def test_example_needs_the_model(filters, embedder, alerts):
    embedder.model = None
    with pytest.raises(ValueError):
        example(filters, alerts, "block", ALERT)


def test_preview_shows_what_a_category_would_stop(filters, alerts, posts):
    example(filters, alerts, "block", ALERT)
    remember(posts, s=sig(ALERT), raw_text=ALERT)
    remember(posts, s=sig("Вечірній Київ"), raw_text="Вечірній Київ")
    preview = filters.preview(alerts, posts.with_vectors())
    assert [(p["text"], p["stopped"]) for p in preview] == [(ALERT, True)]


def test_category_editing(filters, alerts):
    example(filters, alerts, "block", ALERT)
    filters.update_category(alerts, name="Тривоги 2", threshold=2)
    cat = filters.categories()[0]
    assert (cat["name"], cat["threshold"], len(cat["examples"])) == ("Тривоги 2", 0.97, 1)
    filters.delete_example(cat["examples"][0]["id"])
    filters.delete_category(alerts)
    assert filters.categories() == []
