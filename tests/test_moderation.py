import asyncio

import pytest

from conftest import remember
from moderation import Moderation, NotFound
from reasons import Reason

ALERT = "Повітряна тривога в області"


@pytest.fixture
def moderation(store, posts, filters, places, settings, telegram):
    store.add_topic("Новини", -1001)
    return Moderation(store, posts, filters, places, settings, telegram)


def run(coro):
    return asyncio.run(coro)


def test_teaching_from_a_forwarded_post_takes_it_out_of_the_group(moderation, posts, telegram, filters):
    pid = remember(posts, raw_text=ALERT)
    cid, removed = run(moderation.teach("Тривоги", "block", post_id=pid))
    assert removed and telegram.removed == [(-1001, 5, 1)]
    assert posts.post(pid)["status"] == "filtered" and posts.post(pid)["filter_cat"] == cid
    assert filters.categories()[0]["examples"][0]["text"] == ALERT


def test_a_keep_example_leaves_the_post_alone(moderation, posts, telegram):
    pid = remember(posts, raw_text=ALERT)
    _, removed = run(moderation.teach("Тривоги", "keep", post_id=pid))
    assert not removed and telegram.removed == []


def test_teaching_from_a_link(moderation, filters):
    cid, removed = run(moderation.teach("Тривоги", "block", link="https://t.me/chan/1"))
    assert not removed and filters.categories()[0]["examples"][0]["text"] == ALERT


def test_release_forwards_a_stopped_post_and_trusts_its_links(moderation, posts, telegram, settings, filters):
    cid = filters.category_id("Тривоги")
    pid = remember(posts, status="filtered", reason=Reason.category("Тривоги", 0.9, cid), src_msgs="10,11",
                   ad_targets="@shop", raw_text=ALERT)
    run(moderation.release(pid))
    assert telegram.forwarded == [(-1001, 10)]
    assert posts.post(pid)["status"] == "sent" and posts.post(pid)["fwd_msg"] == 501
    assert "@shop" in settings.ads_allowed
    assert filters.categories()[0]["examples"][0]["polarity"] == "keep"


def test_release_needs_the_post_and_its_messages(moderation, posts):
    with pytest.raises(NotFound):
        run(moderation.release(999))
    pid = remember(posts, status="filtered", src_msgs="")
    with pytest.raises(ValueError):
        run(moderation.release(pid))


def test_stopping_a_place_from_a_post(moderation, posts, telegram, places):
    pid = remember(posts, raw_text="Вибухи в Павлограді")
    place, removed = run(moderation.stop_place("Павлоград", "block", post_id=pid))
    assert removed and posts.post(pid)["status"] == "filtered"
    assert any(p["id"] == place for p in places.all())


def test_only_posts_in_a_group_can_leave_it(moderation, posts, telegram):
    stopped = remember(posts, status="filtered")
    assert not run(moderation.drop_from_group(stopped))
    assert not run(moderation.drop_from_group(999))
    album = remember(posts, src_msgs="1,2,3")
    assert run(moderation.drop_from_group(album)) and telegram.removed == [(-1001, 5, 3)]
