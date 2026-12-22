"""The HTTP contract the admin page relies on, with Telegram replaced by a stub."""

import asyncio
import collections

import pytest
from aiohttp.test_utils import TestClient, TestServer

import api
from conftest import remember
from moderation import Moderation

TOKEN = "secret"


class StubTelegram:
    def is_connected(self):
        return True

    async def dialogs(self, refresh, exclude):
        return [d for d in [{"id": -100500, "title": "Канал", "kind": "channel", "username": "chan",
                             "archived": False}] if d["id"] not in exclude]

    async def follow(self, chat_id):
        return "Канал"

    async def set_muted(self, chat_id, on):
        pass

    async def leave(self, chat_id):
        pass

    async def create_group(self, title, about):
        return -1009

    async def group_photo(self, chat_id):
        return None

    async def set_group_photo(self, chat_id, image):
        return "data:image/jpeg;base64,"


@pytest.fixture
def deps(store, settings, posts, filters, places, telegram):
    return api.Deps(telegram=StubTelegram(), store=store, settings=settings, posts=posts, filters=filters,
                    places=places, moderation=Moderation(store, posts, filters, places, settings, telegram),
                    activity=collections.deque(), me="Я", bot="bot")


@pytest.fixture
def call(deps):
    """call(method, path, body=None, token=TOKEN) -> (status, json)."""
    def run(method, path, body=None, token=TOKEN):
        async def go():
            async with TestClient(TestServer(api.make_app(deps, TOKEN))) as client:
                headers = {"X-Token": token} if token else {}
                resp = await client.request(method, path, json=body, headers=headers)
                return resp.status, await resp.json()
        return asyncio.run(go())
    return run


def test_token_is_required(call):
    assert call("GET", "/health", token=None)[0] == 401
    assert call("GET", "/health", token="wrong")[0] == 401
    status, health = call("GET", "/health")
    assert status == 200 and health["ok"] is True and health["today"] == {"sent": 0, "dup": 0, "filtered": 0}


def test_state(call, store):
    store.add_topic("Новини", -1001)
    status, state = call("GET", "/state")
    assert status == 200
    assert state["topics"] == [{"id": 1, "name": "Новини", "count": 0}]
    assert state["dedup"]["mode"] == "shadow"
    assert state["sources"] == [{"id": -100500, "title": "Канал", "kind": "channel", "username": "chan",
                                 "archived": False, "topic_id": None, "hidden": False, "muted": False}]


def test_sources_and_topics(call, store):
    status, body = call("POST", "/topics", {"name": "Новини"})
    assert status == 200 and store.topic("Новини").chat_id == -1009
    assert call("POST", "/topics", {"name": "Новини"})[0] == 409
    assert call("POST", "/topics", {"name": " "})[0] == 400
    tid = body["id"]
    assert call("POST", "/route", {"source_id": -100500, "topic_id": tid})[0] == 200
    assert store.route(-100500).id == tid
    assert call("POST", "/route", {"source_id": -100500, "topic_id": 99})[0] == 404
    call("POST", "/mute", {"source_id": -100500, "muted": True})
    assert -100500 in store.muted_ids() and store.route(-100500) is None
    call("POST", "/mute", {"source_id": -100500, "muted": False})
    assert -100500 not in store.muted_ids()
    assert call("GET", f"/topics/photo?id={tid}") == (200, {"photo": None})
    assert call("POST", "/topics/photo", {"id": tid, "image": "data:image/png;base64,"})[0] == 200
    assert call("POST", "/leave", {"source_id": -100500}) == (200, {"ok": True})


def test_dedup_settings(call):
    status, body = call("POST", "/dedup", {"mode": "on", "threshold": 0.9, "alone": {"topic_id": 7, "on": True}})
    assert status == 200
    assert (body["mode"], body["threshold"], body["alone"]) == ("on", 0.9, [7])
    assert call("POST", "/dedup", {"mode": "maybe"})[0] == 400
    assert call("POST", "/dedup", {"recent_minutes": 45})[1]["recent_minutes"] == 45


def test_ads_settings(call):
    _, body = call("POST", "/ads", {"enabled": False, "allow": "@friends"})
    assert body["ads"]["enabled"] is False and body["ads"]["allowed"] == ["@friends"]
    _, body = call("POST", "/ads", {"disallow": "@friends"})
    assert body["ads"]["allowed"] == []
    _, body = call("POST", "/ads", {"add_word": {"kind": "offer", "word": "акційн"}})
    assert "акційн" in body["ads"]["words"]["offer"]
    _, body = call("POST", "/ads", {"drop_word": {"kind": "offer", "word": "акційн"}})
    assert "акційн" not in body["ads"]["words"]["offer"]
    assert call("POST", "/ads", {"add_word": {"kind": "offer", "word": "а"}})[0] == 400


def test_keywords(call):
    _, body = call("POST", "/keywords", {"text": "казино"})
    kid = body["keywords"][0]["id"]
    assert call("POST", "/keywords", {"text": "ab"})[0] == 400
    _, body = call("POST", "/keywords/delete", {"id": kid})
    assert body["keywords"] == []


def test_categories_from_text(call):
    status, body = call("POST", "/examples", {"category": "Тривоги", "text": "Повітряна тривога в області"})
    assert status == 200 and body["categories"][0]["name"] == "Тривоги"
    cid = body["category_id"]
    _, body = call("POST", "/categories/update", {"id": cid, "threshold": 0.9})
    assert body["categories"][0]["threshold"] == 0.9
    _, body = call("POST", "/categories/delete", {"id": cid})
    assert body["categories"] == []


def test_places(call):
    status, body = call("POST", "/places", {"name": "Малокатеринівка", "kind": "block"})
    assert status == 200 and any(p["name"] == "Малокатеринівка" for p in body["places"])
    _, body = call("POST", "/places/topic", {"topic_id": 7, "on": True})
    assert 7 in body["place_topics"]
    assert call("POST", "/places", {"name": "Х", "kind": "block"})[0] == 400


def test_posts_and_stats(call, posts):
    import dedup as dd
    from reasons import Reason
    posts.remember(1, 100, "Канал", "https://t.me/c/1", -1001, 5, dd.Signature(text=""),
                   raw_text="Новина", status="filtered", reason=Reason.keyword("казино"))
    _, body = call("GET", "/posts")
    assert body["posts"][0]["reason"] == "ключове слово «казино»"
    _, body = call("GET", "/stats?tz=-120")
    assert body["scopes"]["all"]["filtered"] == 1
    _, body = call("POST", "/stats", {"apart": None})
    assert body == {"apart": None}


def test_today_starts_at_the_viewers_midnight(call, posts, db):
    import time
    import stats
    start = stats.day_start(time.time(), -120)
    before, after = remember(posts, source=1), remember(posts, source=2)
    db.execute("UPDATE posts SET ts=? WHERE id=?", (start - 10, before))
    db.execute("UPDATE posts SET ts=? WHERE id=?", (start + 1, after))
    assert call("GET", "/health?tz=-120")[1]["today"]["sent"] == 1


def test_big_answers_are_gzipped(deps, posts):
    for _ in range(10):
        remember(posts)

    async def go():
        async with TestClient(TestServer(api.make_app(deps, TOKEN))) as client:
            gz = {"X-Token": TOKEN, "Accept-Encoding": "gzip"}
            page = await client.get("/", headers=gz)
            listed = await client.get("/posts", headers=gz)
            small = await client.get("/health", headers=gz)
            return ([r.headers.get("Content-Encoding") for r in (page, listed, small)],
                    await page.text(), len((await listed.json())["posts"]))
    encodings, page, n = asyncio.run(go())
    assert encodings == ["gzip", "gzip", None] and "<html" in page and n == 10
