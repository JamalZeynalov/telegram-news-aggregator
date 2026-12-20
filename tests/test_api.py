"""The HTTP contract the admin page relies on, with Telegram replaced by a stub."""

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

import api
from settings import Settings

TOKEN = "secret"


class StubTelegram:
    def is_connected(self):
        return True

    async def iter_dialogs(self):
        return
        yield


async def noop(*_args):
    return None


@pytest.fixture
def deps(store, posts, filters, places):
    return api.Deps(client=StubTelegram(), store=store, settings=Settings(store),
                    archive_and_mute=noop, create_group=noop, me="Я", bot="bot",
                    set_muted=noop, posts=posts, filters=filters, places=places,
                    reforward=noop, unforward=noop)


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
    assert state["dedup"]["mode"] == "shadow" and state["sources"] == []


def test_dedup_settings(call):
    status, body = call("POST", "/dedup", {"mode": "on", "threshold": 0.9, "alone": {"topic_id": 7, "on": True}})
    assert status == 200
    assert (body["mode"], body["threshold"], body["alone"]) == ("on", 0.9, [7])
    assert call("POST", "/dedup", {"mode": "maybe"})[0] == 400


def test_ads_settings(call):
    _, body = call("POST", "/ads", {"enabled": False, "allow": "@friends"})
    assert body["ads"] == {"enabled": False, "allowed": ["@friends"]}
    _, body = call("POST", "/ads", {"disallow": "@friends"})
    assert body["ads"]["allowed"] == []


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
