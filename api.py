"""Local HTTP API for the desktop app (127.0.0.1 only, token-protected).

GET  /state            topics, every channel/group you're in, recent activity
POST /route            {"source_id": int, "topic_id": int | null}
POST /topics           {"name": str}          creates a Telegram group + topic
POST /topics/delete    {"id": int}            the Telegram group stays
POST /hide             {"source_id": int, "hidden": bool}   hide from the app only
POST /leave            {"source_id": int}     leave the channel/group in Telegram
GET  /                the admin page (no token needed; it asks the API with one)
GET  /health?tz=  /logs?lines=50   POST /restart   (tz: JS getTimezoneOffset; "today" starts at its midnight)
POST /mute             {"source_id": int, "muted": bool}    archive, silence, auto-read
GET  /posts?topic=id   recent posts (sent, flagged, filtered), categories, keywords
POST /posts/keep       {"post_id"}   filtered by mistake: teach the category, forward it
POST /examples         {"category_id" | "category": name, "polarity": block|keep, "post_id" | "link" | "text"}
POST /examples/delete  {"id"}
GET  /categories/preview?id=&threshold=   recent posts the category would stop
POST /categories/update {"id", "name"?, "threshold"?}
POST /categories/delete {"id"}
POST /keywords         {"text"}      POST /keywords/delete {"id"}
POST /dedup            {"mode": off|shadow|on, "threshold": 0.5..0.99, "recent_threshold", "recent_minutes", "alone": {"topic_id", "on"}}
POST /ads              {"enabled"?: bool, "allow"?: "@name", "disallow"?: "@name"}   the ad filter
                       {"add_word" | "drop_word": {"kind": offer|action, "word"}}   words of shops' ads
GET  /places/suggest?post_id=   place chips for a post (known places and new names)
POST /places           {"name", "kind": block|allow, "stems"?, "post_id"?}   post_id: drop its copy from the group
POST /places/update    {"id", "name"?, "kind"?, "stems"?}    POST /places/delete {"id"}
POST /places/topic     {"topic_id", "on"}    GET /places/preview   what the location filter stops
GET  /topics/photo?id=  {"photo": data URL | null}   the group's current picture
POST /topics/photo     {"id", "image": data URL}   set the group's picture
GET  /stats?tz=        the week's numbers (tz: JS getTimezoneOffset)   POST /stats {"apart": topic_id | null}

Errors: {"error": text}; 400 for bad input, 404 for what is gone.
"""

import asyncio
import base64
import collections
import dataclasses
import logging
import os
import re
import resource
import secrets
import sys
import time
from dataclasses import dataclass
from typing import Protocol

from aiohttp import web

import stats
from filters import Filters
from geo import Places
from moderation import Moderation, NotFound
from posts import Posts
from settings import Settings
from storage import Storage, Topic

log = logging.getLogger("api")
PORT = 8765
COMPRESS_FROM = 4096  # answers bigger than this many bytes are gzipped
HERE = os.path.dirname(os.path.abspath(__file__))
RSS_UNIT = 1024 * 1024 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KiB on Linux


class Telegram(Protocol):
    """What the admin needs from Telegram (telegram_io.Telegram)."""

    def is_connected(self) -> bool: ...

    async def dialogs(self, refresh: bool, exclude: set[int]) -> list[dict]: ...

    async def follow(self, chat_id: int) -> str: ...

    async def set_muted(self, chat_id: int, on: bool) -> None: ...

    async def leave(self, chat_id: int) -> None: ...

    async def create_group(self, title: str, about: str) -> int: ...

    async def group_photo(self, chat_id: int) -> str | None: ...

    async def set_group_photo(self, chat_id: int, image: bytes) -> str: ...


@dataclass
class Deps:
    telegram: Telegram
    store: Storage
    settings: Settings
    posts: Posts
    filters: Filters
    places: Places
    moderation: Moderation
    activity: collections.deque  # the forwarder's recent decisions, newest last
    me: str
    bot: str


def load_token(path: str) -> str:
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_urlsafe(24))
        os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip()


def ok(**body) -> web.Response:
    return web.json_response(body or {"ok": True})


def make_app(d: Deps, token: str) -> web.Application:
    started = time.time()

    @web.middleware
    async def guard(request, handler):
        if request.path == "/" and request.method == "GET":
            return _compressed(await handler(request))  # the admin page itself holds no secrets
        if not secrets.compare_digest(request.headers.get("X-Token", "").encode(), token.encode()):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            return _compressed(await handler(request))
        except web.HTTPException:
            raise
        except NotFound as e:
            return web.json_response({"error": str(e)}, status=404)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        except Exception as e:  # noqa: BLE001 — surface the reason to the app
            log.exception("api error")
            return web.json_response({"error": str(e)}, status=500)

    app = web.Application(middlewares=[guard], client_max_size=20 * 1024 * 1024)  # photo uploads
    app.add_routes(_service_routes(d, started) + _source_routes(d, started) + _filter_routes(d))
    return app


def _compressed(resp):
    """Big answers go gzipped: the app reads them through an SSH tunnel, and the posts list is ~500 KB."""
    if isinstance(resp, web.Response) and resp.body is not None and len(resp.body) > COMPRESS_FROM:
        resp.enable_compression()
    return resp


def _tz(request) -> int:
    """The viewer's JS getTimezoneOffset(); the server's own when not given."""
    tz = request.query.get("tz", "")
    return int(tz) if re.fullmatch(r"-?\d{1,4}", tz) else -time.localtime().tm_gmtoff // 60


def _topic(d: Deps, topic_id) -> Topic:
    topic = d.store.topic_by_id(int(topic_id))
    if not topic:
        raise NotFound("no such topic")
    return topic


# ---------- the service: page, health, logs, statistics ----------

def _service_routes(d: Deps, started: float) -> list:
    async def page(request):
        with open(os.path.join(HERE, "app", "index.html"), "rb") as f:
            return web.Response(body=f.read(), content_type="text/html", charset="utf-8",
                                headers={"Cache-Control": "no-store"})

    async def health(request):
        return web.json_response({
            "ok": d.telegram.is_connected(), "started_at": started, "uptime": time.time() - started,
            "rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / RSS_UNIT, 1),
            "last_post": d.activity[-1]["t"] if d.activity else None,
            "dedup_mode": d.settings.dedup_mode, "today": today(_tz(request)),
        })

    def today(tz: int) -> dict:
        counts = d.posts.status_counts(stats.day_start(time.time(), tz))
        return {"sent": counts.get("sent", 0) + counts.get("similar", 0),
                "dup": counts.get("dup", 0) + counts.get("similar", 0),
                "filtered": counts.get("filtered", 0)}

    def apart() -> int | None:
        return d.settings.stats_apart({t.id for t, _ in d.store.topics()})

    async def week(request):
        return web.json_response(stats.week(d.posts.db, apart(), _tz(request)))

    async def set_apart(request):
        d.settings.set_stats_apart((await request.json()).get("apart"))
        return ok(apart=apart())

    async def logs(request):
        n = min(500, int(request.query.get("lines", 50)))
        path = os.path.join(HERE, "aggregator.log")
        if not os.path.exists(path):
            return ok(lines=[])
        with open(path, errors="replace") as f:
            return ok(lines=[ln.rstrip("\n") for ln in collections.deque(f, maxlen=n)])

    async def restart(request):
        """Exit after answering; launchd / systemd (KeepAlive / Restart=always) starts us again."""
        asyncio.get_running_loop().call_later(0.5, os._exit, 3)
        return ok()

    return [
        web.get("/", page),
        web.get("/health", health),
        web.get("/logs", logs),
        web.get("/stats", week),
        web.post("/stats", set_apart),
        web.post("/restart", restart),
    ]


# ---------- sources and topic groups ----------

def _source_routes(d: Deps, started: float) -> list:
    async def sources(refresh: bool) -> list[dict]:
        own = {t.chat_id for t, _ in d.store.topics()} | d.settings.own_chats
        routes, hidden, muted = d.store.route_map(), d.store.hidden_ids(), d.store.muted_ids()
        return [{**s, "topic_id": routes.get(s["id"]), "hidden": s["id"] in hidden, "muted": s["id"] in muted}
                for s in await d.telegram.dialogs(refresh, own)]

    async def state(request):
        return web.json_response({
            "me": d.me, "bot": d.bot, "started_at": started,
            "topics": [{"id": t.id, "name": t.name, "count": n} for t, n in d.store.topics()],
            "sources": await sources(request.query.get("refresh") == "1"),
            "activity": list(reversed(d.activity)),
            "dedup": _dedup_state(d),
        })

    async def route(request):
        body = await request.json()
        source_id = int(body["source_id"])
        if body.get("topic_id") is None:
            d.store.remove_route(source_id)
            return ok()
        topic = _topic(d, body["topic_id"])
        d.store.set_route(source_id, await d.telegram.follow(source_id), topic)
        return ok()

    async def new_topic(request):
        name = str((await request.json()).get("name", "")).strip()
        if not name:
            raise ValueError("name is empty")
        if d.store.topic(name):
            return web.json_response({"error": "topic exists"}, status=409)
        chat_id = await d.telegram.create_group(name, f"Агрегатор новин: {name}")
        return ok(id=d.store.add_topic(name, chat_id).id)

    async def delete_topic(request):
        topic = d.store.topic_by_id(int((await request.json())["id"]))
        if topic:
            d.store.delete_topic(topic)
        return ok()

    async def topic_photo(request):
        return ok(photo=await d.telegram.group_photo(_topic(d, request.query["id"]).chat_id))

    async def set_topic_photo(request):
        body = await request.json()
        topic = _topic(d, body["id"])
        try:
            image = base64.b64decode(str(body["image"]).split(",", 1)[-1])
        except ValueError:
            raise ValueError("це не картинка")
        return ok(photo=await d.telegram.set_group_photo(topic.chat_id, image))

    async def hide(request):
        body = await request.json()
        d.store.set_hidden(int(body["source_id"]), bool(body.get("hidden", True)))
        return ok()

    async def mute(request):
        body = await request.json()
        source_id, on = int(body["source_id"]), bool(body.get("muted", True))
        await d.telegram.set_muted(source_id, on)
        d.store.set_muted(source_id, on)
        return ok()

    async def leave(request):
        source_id = int((await request.json())["source_id"])
        await d.telegram.leave(source_id)
        d.store.remove_route(source_id)
        d.store.set_hidden(source_id, False)
        return ok()

    return [
        web.get("/state", state),
        web.post("/route", route),
        web.post("/topics", new_topic),
        web.post("/topics/delete", delete_topic),
        web.get("/topics/photo", topic_photo),
        web.post("/topics/photo", set_topic_photo),
        web.post("/hide", hide),
        web.post("/mute", mute),
        web.post("/leave", leave),
    ]


# ---------- posts, filters, duplicates ----------

def _dedup_state(d: Deps) -> dict:
    s = d.settings
    return {"mode": s.dedup_mode, "threshold": s.dedup_threshold,
            "recent_threshold": s.dedup_recent_threshold, "recent_minutes": s.dedup_recent_minutes,
            "alone": sorted(s.dedup_alone)}


def _filter_routes(d: Deps) -> list:
    m = d.moderation

    def filters_state() -> dict:
        return {"categories": d.filters.categories(), "keywords": d.filters.keywords(),
                "ads": {"enabled": d.settings.ads_enabled, "allowed": sorted(d.settings.ads_allowed),
                        "words": dataclasses.asdict(d.settings.ad_words)},
                "places": d.places.all(), "place_topics": d.places.topics()}

    def places_state() -> dict:
        return {"would_stop": sum(p["stopped"] for p in m.place_preview()), **filters_state()}

    async def posts(request):
        topic = request.query.get("topic")
        recent = d.posts.recent(int(topic) if topic else None)
        return ok(posts=recent, originals=d.posts.originals(recent), **filters_state(), dedup=_dedup_state(d))

    async def set_dedup(request):
        body = await request.json()
        if "mode" in body:
            d.settings.dedup_mode = body["mode"]
        if "threshold" in body:
            d.settings.dedup_threshold = float(body["threshold"])
        if "alone" in body:  # {"alone": {"topic_id": int, "on": bool}}: compare only inside the topic
            d.settings.set_dedup_alone(int(body["alone"]["topic_id"]), bool(body["alone"].get("on")))
        if "recent_threshold" in body:
            d.settings.dedup_recent_threshold = float(body["recent_threshold"])
        if "recent_minutes" in body:
            d.settings.dedup_recent_minutes = int(body["recent_minutes"])
        return web.json_response(_dedup_state(d))

    async def set_ads(request):
        body = await request.json()
        if "enabled" in body:
            d.settings.ads_enabled = bool(body["enabled"])
        if body.get("allow"):
            d.settings.allow_ads([body["allow"]])
        if body.get("disallow"):
            d.settings.disallow_ads(str(body["disallow"]))
        if body.get("add_word"):
            d.settings.add_ad_word(body["add_word"]["kind"], body["add_word"]["word"])
        if body.get("drop_word"):
            d.settings.drop_ad_word(body["drop_word"]["kind"], body["drop_word"]["word"])
        return ok(**filters_state())

    async def keep_post(request):
        await m.release(int((await request.json())["post_id"]))
        return ok()

    async def add_example(request):
        body = await request.json()
        category = int(body["category_id"]) if body.get("category_id") else str(body.get("category", ""))
        cid, removed = await m.teach(
            category, body.get("polarity", "block"), post_id=int(body["post_id"]) if body.get("post_id") else None,
            link=str(body["link"]) if body.get("link") else None, text=str(body.get("text", "")))
        return ok(category_id=cid, removed=removed, would_stop=sum(p["stopped"] for p in m.category_preview(cid)),
                  **filters_state())

    async def delete_example(request):
        d.filters.delete_example(int((await request.json())["id"]))
        return ok(**filters_state())

    async def preview(request):
        q = request.query
        return ok(posts=m.category_preview(int(q["id"]), float(q["threshold"]) if q.get("threshold") else None))

    async def update_category(request):
        body = await request.json()
        d.filters.update_category(int(body["id"]), body.get("name"),
                                  float(body["threshold"]) if "threshold" in body else None)
        return ok(**filters_state())

    async def category_topic(request):
        body = await request.json()
        d.filters.set_category_topic(int(body["id"]), int(body["topic_id"]), bool(body["on"]))
        return ok(**filters_state())

    async def delete_category(request):
        d.filters.delete_category(int((await request.json())["id"]))
        return ok(**filters_state())

    async def add_keyword(request):
        d.filters.add_keyword(str((await request.json()).get("text", "")))
        return ok(**filters_state())

    async def delete_keyword(request):
        d.filters.delete_keyword(int((await request.json())["id"]))
        return ok(**filters_state())

    async def place_suggest(request):
        post = d.posts.post(int(request.query["post_id"])) or {}
        return ok(chips=d.places.suggest(post.get("text") or ""))

    async def add_place(request):
        body = await request.json()
        pid, removed = await m.stop_place(str(body.get("name", "")), str(body.get("kind", "block")),
                                          str(body.get("stems") or ""),
                                          int(body["post_id"]) if body.get("post_id") else None)
        return ok(id=pid, removed=removed, **places_state())

    async def update_place(request):
        body = await request.json()
        d.places.update(int(body["id"]), body.get("name"), body.get("kind"), body.get("stems"))
        return ok(**places_state())

    async def delete_place(request):
        d.places.delete(int((await request.json())["id"]))
        return ok(**places_state())

    async def place_topic(request):
        body = await request.json()
        d.places.set_topic(int(body["topic_id"]), bool(body["on"]))
        return ok(**filters_state())

    async def place_preview(request):
        return ok(posts=m.place_preview())

    return [
        web.get("/posts", posts),
        web.post("/posts/keep", keep_post),
        web.post("/dedup", set_dedup),
        web.post("/ads", set_ads),
        web.post("/examples", add_example),
        web.post("/examples/delete", delete_example),
        web.get("/categories/preview", preview),
        web.post("/categories/update", update_category),
        web.post("/categories/delete", delete_category),
        web.post("/categories/topic", category_topic),
        web.post("/keywords", add_keyword),
        web.post("/keywords/delete", delete_keyword),
        web.get("/places/suggest", place_suggest),
        web.post("/places", add_place),
        web.post("/places/update", update_place),
        web.post("/places/delete", delete_place),
        web.post("/places/topic", place_topic),
        web.get("/places/preview", place_preview),
    ]


async def start(d: Deps, token: str) -> web.AppRunner:
    runner = web.AppRunner(make_app(d, token), access_log=None)
    await runner.setup()
    # API_HOST: always 127.0.0.1. The Mac app reaches the server through an SSH tunnel.
    host = os.environ.get("API_HOST", "127.0.0.1")
    await web.TCPSite(runner, host, PORT).start()
    log.info("API on http://%s:%s", host, PORT)
    return runner
