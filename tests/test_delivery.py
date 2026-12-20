import asyncio
import io
import time

import pytest
from PIL import Image

import reasons
from conftest import TEXT, age, at_cos, incoming
from delivery import Delivery, decide
from dedup import Match
from reasons import Reason
from storage import Topic

NEWS = Topic(1, "Новини", -1001)


def picture() -> bytes:
    img = Image.new("RGB", (64, 64), "white")
    for x in range(32):
        img.putpixel((x, x), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def delivery(telegram, posts, filters, embedder, settings):
    settings.dedup_mode = "on"
    return Delivery(telegram, posts, filters, embedder, settings)


def deliver(delivery, post, topic=NEWS):
    asyncio.run(delivery.deliver(topic, post))


def statuses(posts):
    return [(p["status"], p["reason"]) for p in reversed(posts.recent())]


def test_new_post_is_forwarded_stored_and_read(delivery, telegram, posts):
    deliver(delivery, incoming())
    assert telegram.forwarded == [(-1001, 1)] and telegram.read == [1]
    assert statuses(posts) == [("sent", None)]
    assert delivery.activity[-1]["source"] == "Канал 100" and delivery.activity[-1]["status"] == ""


def test_replayed_post_is_skipped(delivery, telegram):
    deliver(delivery, incoming())
    deliver(delivery, incoming())
    assert len(telegram.forwarded) == 1


def test_keyword_stops_a_post(delivery, telegram, filters, posts):
    filters.add_keyword("мобілізації")
    deliver(delivery, incoming())
    assert telegram.forwarded == [] and telegram.read == [1]
    assert statuses(posts) == [("filtered", "ключове слово «мобілізації»")]


def test_duplicate_from_another_channel_is_hidden(delivery, telegram, posts):
    deliver(delivery, incoming(source=100))
    deliver(delivery, incoming(source=200, msg_ids=(7,)))
    assert telegram.forwarded == [(-1001, 1)]
    assert statuses(posts)[1] == ("dup", "як у «Канал 100» (100%)")
    assert posts.recent()[0]["dup_of"] == posts.recent()[1]["id"]


def test_shadow_mode_forwards_and_flags(delivery, telegram, posts, settings):
    settings.dedup_mode = "shadow"
    deliver(delivery, incoming(source=100))
    deliver(delivery, incoming(source=200, msg_ids=(7,)))
    assert len(telegram.forwarded) == 2
    assert statuses(posts)[1][0] == "similar"


def test_photo_version_replaces_the_text_one(delivery, telegram, posts):
    deliver(delivery, incoming(msg_ids=(1,)))
    telegram.photos[2] = picture()
    deliver(delivery, incoming(msg_ids=(2,), photo=True))
    assert telegram.forwarded == [(-1001, 1), (-1001, 2)]
    assert telegram.removed == [(-1001, 501, 1)]
    assert statuses(posts) == [("dup", reasons.REPLACED.text), ("sent", reasons.PHOTO_VERSION.text)]


def test_picture_added_by_an_edit_replaces_the_copy(delivery, telegram, posts):
    deliver(delivery, incoming())
    assert delivery.awaits_media(100, 1) and not delivery.awaits_media(100, 2)
    asyncio.run(delivery.media_added(NEWS, incoming(photo=True)))
    assert telegram.removed == [(-1001, 501, 1)]
    assert posts.recent()[0]["group_msg"] == 502
    assert not delivery.awaits_media(100, 1)


def test_album_is_one_post(delivery, telegram, posts):
    deliver(delivery, incoming(msg_ids=(3, 4, 5)))
    assert telegram.forwarded == [(-1001, 3)] and telegram.read == [5]
    assert not delivery.awaits_media(100, 3)


def test_decide():
    match = Match(post_id=9, kind="text", score=0.9, source_title="Інший")
    stop = Reason.keyword("казино")
    assert decide("on", stop, match, None).status == "filtered"
    assert (decide("on", None, match, None).status, decide("on", None, match, None).forward) == ("dup", False)
    assert (decide("shadow", None, match, None).status, decide("shadow", None, match, None).forward) == ("similar", True)
    plain = decide("on", None, None, None)
    assert (plain.status, plain.reason, plain.forward) == ("sent", None, True)


def test_lower_bar_for_posts_minutes_apart(delivery, telegram, embedder, posts):
    other = "Уряд ухвалив закон: нові правила мобілізації і бронювання для працівників"
    embedder.model.vectors[other] = at_cos(0.75)
    deliver(delivery, incoming(source=100))
    deliver(delivery, incoming(source=200, msg_ids=(7,), text=other))
    assert statuses(posts)[1][0] == "dup"
    assert TEXT != other


def test_a_post_telegram_refuses_stays_in_the_admin(delivery, telegram, posts):
    async def refuse(chat_id, post):
        raise RuntimeError("CHAT_WRITE_FORBIDDEN")
    telegram.forward = refuse
    deliver(delivery, incoming())
    assert statuses(posts) == [("filtered", "не вдалося переслати: CHAT_WRITE_FORBIDDEN")]
    assert telegram.read == [1] and not delivery.awaits_media(100, 1)


def handled_an_hour_ago(delivery, db, posts):
    """The channel's first post went through live an hour ago: recovery counts from there."""
    deliver(delivery, incoming(msg_ids=(1,)))
    age(db, posts.recent()[0]["id"], 3600)


def recover(delivery):
    return asyncio.run(delivery.recover(NEWS, -100100))


def test_recover_delivers_a_post_live_updates_missed(delivery, telegram, posts, db):
    handled_an_hour_ago(delivery, db, posts)
    now = time.time()
    telegram.channel = [incoming(msg_ids=(1,), date=now - 3700),
                        incoming(msg_ids=(2, 3, 4), text="Вночі вдарили по Харкову", photo=True, date=now - 600)]
    assert recover(delivery) == 1
    assert telegram.forwarded[-1] == (-1001, 2) and telegram.read[-1] == 4
    assert recover(delivery) == 0  # handled now


def test_recover_leaves_posts_that_may_still_be_on_their_way(delivery, telegram, posts, db):
    handled_an_hour_ago(delivery, db, posts)
    telegram.channel = [incoming(msg_ids=(2,), text="Щойно", date=time.time() - 10)]
    assert recover(delivery) == 0


def test_recover_skips_a_channel_nothing_was_handled_from(delivery, telegram):
    """Routed a minute ago: its last hours are not sent."""
    telegram.channel = [incoming(msg_ids=(2,), date=time.time() - 600)]
    assert recover(delivery) == 0 and telegram.forwarded == []


def test_recover_skips_posts_older_than_the_first_handled(delivery, telegram, posts, db):
    handled_an_hour_ago(delivery, db, posts)
    telegram.channel = [incoming(msg_ids=(0,), text="Ще до маршруту", date=time.time() - 2 * 3600)]
    assert recover(delivery) == 0


def test_a_post_being_delivered_is_not_delivered_twice(delivery, telegram):
    """A replayed update (or recovery) while the live one is still on its way."""
    async def both():
        await asyncio.gather(delivery.deliver(NEWS, incoming()), delivery.deliver(NEWS, incoming()))
    asyncio.run(both())
    assert telegram.forwarded == [(-1001, 1)]


def test_a_check_telegram_never_answers_does_not_lose_the_post(delivery, telegram, monkeypatch):
    monkeypatch.setattr("delivery.NETWORK_WAIT", 0.05)

    async def never(post):
        await asyncio.sleep(3600)
    telegram.history = never
    telegram.photo = never
    deliver(delivery, incoming(photo=True))
    assert telegram.forwarded == [(-1001, 1)]
