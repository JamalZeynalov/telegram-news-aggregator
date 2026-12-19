"""Local HTTP API for the desktop app (127.0.0.1 only, token-protected).

GET  /state            topics, every channel/group you're in, recent activity
POST /route            {"source_id": int, "topic_id": int | null}
POST /topics           {"name": str}          creates a Telegram group + topic
POST /topics/delete    {"id": int}            the Telegram group stays
POST /hide             {"source_id": int, "hidden": bool}   hide from the app only
POST /leave            {"source_id": int}     leave the channel/group in Telegram
GET  /                the admin page (no token needed; it asks the API with one)
GET  /health  /logs?lines=50   POST /restart
POST /mute             {"source_id": int, "muted": bool}    archive, silence, auto-read
GET  /posts?topic=id   recent posts (sent, flagged, filtered), categories, keywords
POST /posts/keep       {"post_id"}   filtered by mistake: teach the category, forward it
POST /examples         {"category_id" | "category": name, "polarity": block|keep, "post_id" | "link" | "text"}
POST /examples/delete  {"id"}
GET  /categories/preview?id=&threshold=   recent posts the category would stop
POST /categories/update {"id", "name"?, "threshold"?}
POST /categories/delete {"id"}
POST /keywords         {"text"}      POST /keywords/delete {"id"}
POST /dedup            {"mode": off|shadow|on, "threshold": 0.5..0.99, "alone": {"topic_id", "on"}}
POST /ads              {"enabled"?: bool, "allow"?: "@name", "disallow"?: "@name"}   the ad filter
GET  /places/suggest?post_id=   place chips for a post (known places and new names)
POST /places           {"name", "kind": block|allow, "stems"?, "post_id"?}   post_id: drop its copy from the group
POST /places/update    {"id", "name"?, "kind"?, "stems"?}    POST /places/delete {"id"}
POST /places/topic     {"topic_id", "on"}    GET /places/preview   what the location filter stops
GET  /topics/photo?id=  {"photo": data URL | null}   the group's current picture
POST /topics/photo     {"id", "image": data URL}   set the group's picture
GET  /stats?tz=        the week's numbers (tz: JS getTimezoneOffset)   POST /stats {"apart": topic_id | null}
"""

import asyncio
import base64
import collections
import io
import re
import logging
import os
import resource
import secrets
import sys
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from aiohttp import web
from telethon import TelegramClient, utils
from PIL import Image
from telethon.tl.functions.channels import EditPhotoRequest, JoinChannelRequest
from telethon.tl.types import Channel, InputChatUploadedPhoto, MessageActionChatEditPhoto

import dedup
import stats
from storage import Storage

log = logging.getLogger("api")
PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
RSS_UNIT = 1024 * 1024 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KiB on Linux
SOURCES_TTL = 60  # seconds the dialog list is cached

# Filled by the forwarder: dicts with t, source, topic, status, score, like.
activity: collections.deque = collections.deque(maxlen=60)


@dataclass
class Deps:
    client: TelegramClient
    store: Storage
    archive_and_mute: Callable[[Channel], Awaitable[None]]
    create_group: Callable[[str, str], Awaitable[int]]
    me: str
    bot: str
    set_muted: Callable[[object, bool], Awaitable[None]]
    dedup: "dedup.Dedup"
    reforward: Callable[[dict], Awaitable[int]]
    unforward: Callable[[dict], Awaitable[None]]


def load_token(path: str) -> str:
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_urlsafe(24))
        os.chmod(path, 0o600)
    return open(path).read().strip()


def make_app(d: Deps, token: str) -> web.Application:
    started = time.time()
    cache: dict = {"at": 0.0, "sources": []}

    def own_chat_ids() -> set[int]:
        ids = {t.chat_id for t, _ in d.store.topics()}
        extra = {d.store.get_setting(k) for k in ("control_chat", "relay_chat")}
        return ids | {int(x) for x in extra if x}

    async def sources(refresh: bool) -> list[dict]:
        if refresh or time.time() - cache["at"] > SOURCES_TTL:
            own = own_chat_ids()
            cache["sources"] = [
                {
                    "id": dlg.id,
                    "title": dlg.name,
                    "kind": "bot" if dlg.is_user else
                            "channel" if dlg.is_channel and not dlg.is_group else "group",
                    "username": getattr(dlg.entity, "username", None),
                    "archived": bool(dlg.archived),
                }
                async for dlg in d.client.iter_dialogs()
                if (dlg.is_channel or dlg.is_group or getattr(dlg.entity, "bot", False))
                # a basic group upgraded to a supergroup stays behind as a dead copy
                and not getattr(dlg.entity, "migrated_to", None)
                and not getattr(dlg.entity, "deactivated", False)
                and dlg.id not in own and getattr(dlg.entity, "username", None) != d.bot
            ]
            cache["at"] = time.time()
        routes, hidden, muted = d.store.route_map(), d.store.hidden_ids(), d.store.muted_ids()
        return [{**s, "topic_id": routes.get(s["id"]), "hidden": s["id"] in hidden,
                 "muted": s["id"] in muted}
                for s in cache["sources"]]

    @web.middleware
    async def auth(request, handler):
        if request.path == "/" and request.method == "GET":
            return await handler(request)  # the admin page itself holds no secrets
        if request.headers.get("X-Token") != token:
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 — surface the reason to the app
            log.exception("api error")
            return web.json_response({"error": str(e)}, status=500)

    async def state(request):
        refresh = request.query.get("refresh") == "1"
        return web.json_response({
            "me": d.me, "bot": d.bot, "started_at": started,
            "topics": [{"id": t.id, "name": t.name, "count": n} for t, n in d.store.topics()],
            "sources": await sources(refresh),
            "activity": list(reversed(activity)),
            "dedup": dedup_state(),
        })

    def dedup_state() -> dict:
        return {
            "mode": d.store.get_setting("dedup_mode") or dedup.DEFAULT_MODE,
            "threshold": float(d.store.get_setting("dedup_threshold") or dedup.DEFAULT_THRESHOLD),
            "recent_threshold": float(d.store.get_setting("dedup_recent_threshold")
                                      or dedup.DEFAULT_RECENT_THRESHOLD),
            "recent_minutes": dedup.RECENT_WINDOW // 60,
            "alone": [int(t) for t in (d.store.get_setting("dedup_alone") or "").split(",") if t.strip()],
        }

    async def set_dedup(request):
        body = await request.json()
        if "mode" in body:
            if body["mode"] not in dedup.MODES:
                return web.json_response({"error": "bad mode"}, status=400)
            d.store.set_setting("dedup_mode", body["mode"])
        if "threshold" in body:
            d.store.set_setting("dedup_threshold", str(min(0.99, max(0.5, float(body["threshold"])))))
        if "alone" in body:  # {"alone": {"topic_id": int, "on": bool}}: compare only inside the topic
            alone = {int(t) for t in (d.store.get_setting("dedup_alone") or "").split(",") if t.strip()}
            tid = int(body["alone"]["topic_id"])
            alone = alone | {tid} if body["alone"].get("on") else alone - {tid}
            d.store.set_setting("dedup_alone", ",".join(map(str, sorted(alone))))
        if "recent_threshold" in body:
            d.store.set_setting("dedup_recent_threshold",
                                str(min(0.99, max(0.5, float(body["recent_threshold"])))))
        return web.json_response(dedup_state())

    def ads_state() -> dict:
        allowed = sorted(filter(None, (d.store.get_setting("ads_allowed") or "").split(",")))
        return {"enabled": (d.store.get_setting("ads_filter") or "on") == "on", "allowed": allowed}

    def allow_ads(targets) -> None:
        allowed = set(filter(None, (d.store.get_setting("ads_allowed") or "").split(",")))
        d.store.set_setting("ads_allowed", ",".join(sorted(allowed | set(targets))))

    def filters_state() -> dict:
        return {"categories": d.dedup.categories(), "keywords": d.dedup.keywords(), "ads": ads_state(),
                "places": d.dedup.geo.all(), "place_topics": d.dedup.geo.topics()}

    async def set_ads(request):
        body = await request.json()
        if "enabled" in body:
            d.store.set_setting("ads_filter", "on" if body["enabled"] else "off")
        if body.get("allow"):
            allow_ads([str(body["allow"]).strip()])
        if body.get("disallow"):
            allowed = set(filter(None, (d.store.get_setting("ads_allowed") or "").split(",")))
            allowed.discard(str(body["disallow"]))
            d.store.set_setting("ads_allowed", ",".join(sorted(allowed)))
        return web.json_response(filters_state())

    async def posts(request):
        topic = request.query.get("topic")
        posts = d.dedup.recent_posts(int(topic) if topic else None)
        return web.json_response({
            "posts": posts, "originals": d.dedup.originals(posts),
            **filters_state(), "dedup": dedup_state()})

    async def text_from_link(link: str) -> str:
        m = re.search(r"t\.me/(?:c/(\d+)|([A-Za-z0-9_]{4,}))/(?:\d+/)?(\d+)", link)
        if not m:
            raise ValueError("це не посилання на пост у Telegram")
        chat = int(f"-100{m[1]}") if m[1] else m[2]
        msg = await d.client.get_messages(chat, ids=int(m[3]))
        if not msg or not msg.message:
            raise ValueError("у цьому пості немає тексту")
        return msg.message

    async def add_example(request):
        """{"category_id" | "category": name, "polarity": block|keep, "post_id" | "link" | "text"}"""
        body = await request.json()
        try:
            cid = int(body["category_id"]) if body.get("category_id") else \
                d.dedup.category_id(str(body.get("category", "")))
            if body.get("post_id"):
                text = (d.dedup.post(int(body["post_id"])) or {}).get("text") or ""
            elif body.get("link"):
                text = await text_from_link(str(body["link"]))
            else:
                text = str(body.get("text", ""))
            await d.dedup.add_example(cid, body.get("polarity", "block"), text)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        removed = False
        if body.get("post_id") and body.get("polarity", "block") == "block":
            removed = await drop_from_group(int(body["post_id"]))
            if removed:
                d.dedup.mark_removed(int(body["post_id"]), cid)
        preview = d.dedup.preview(cid)
        return web.json_response({"category_id": cid, "removed": removed,
                                  "would_stop": sum(p["stopped"] for p in preview), **filters_state()})

    async def keep_post(request):
        """A filtered post was important: teach its category and forward it now."""
        post_id = int((await request.json())["post_id"])
        post = d.dedup.post(post_id)
        if not post:
            return web.json_response({"error": "пост не знайдено"}, status=404)
        try:
            if post["filter_cat"] and post["text"]:
                await d.dedup.add_example(post["filter_cat"], "keep", post["text"])
            if post["ad_targets"]:  # not an ad: never flag these links again
                allow_ads(post["ad_targets"].split(","))
            fwd = await d.reforward(post)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        d.dedup.mark_sent(post_id, fwd)
        return web.json_response({"ok": True})

    async def preview(request):
        q = request.query
        thr = float(q["threshold"]) if q.get("threshold") else None
        return web.json_response({"posts": d.dedup.preview(int(q["id"]), thr)})

    async def update_category(request):
        body = await request.json()
        d.dedup.update_category(int(body["id"]), body.get("name"),
                                float(body["threshold"]) if "threshold" in body else None)
        return web.json_response(filters_state())

    async def category_topic(request):
        body = await request.json()
        d.dedup.set_category_topic(int(body["id"]), int(body["topic_id"]), bool(body["on"]))
        return web.json_response(filters_state())

    async def delete_category(request):
        d.dedup.delete_category(int((await request.json())["id"]))
        return web.json_response(filters_state())

    async def delete_example(request):
        d.dedup.delete_example(int((await request.json())["id"]))
        return web.json_response(filters_state())

    async def add_keyword(request):
        try:
            d.dedup.add_keyword(str((await request.json()).get("text", "")))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response(filters_state())

    async def delete_keyword(request):
        d.dedup.delete_keyword(int((await request.json())["id"]))
        return web.json_response(filters_state())

    async def drop_from_group(post_id: int) -> bool:
        """You marked a forwarded post as unwanted: delete the bot's copy, keep it here."""
        post = d.dedup.post(post_id)
        if not (post and post["status"] in ("sent", "similar") and post["fwd_msg"]):
            return False
        try:
            await d.unforward(post)
        except Exception:
            log.exception("could not delete the forwarded copy")
            return False
        return True

    def place_stops() -> int:
        return sum(p["stopped"] for p in d.dedup.geo.preview())

    async def place_suggest(request):
        post = d.dedup.post(int(request.query["post_id"])) or {}
        return web.json_response({"chips": d.dedup.geo.suggest(post.get("text") or "")})

    async def add_place(request):
        body = await request.json()
        try:
            pid = d.dedup.geo.add(str(body.get("name", "")), str(body.get("kind", "block")), str(body.get("stems") or ""))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        removed = False
        if body.get("post_id") and body.get("kind", "block") == "block":
            post_id = int(body["post_id"])
            removed = await drop_from_group(post_id)
            if removed:
                d.dedup.mark_removed(post_id, None)
        return web.json_response({"id": pid, "removed": removed, "would_stop": place_stops(), **filters_state()})

    async def update_place(request):
        body = await request.json()
        try:
            d.dedup.geo.update(int(body["id"]), body.get("name"), body.get("kind"), body.get("stems"))
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response({"would_stop": place_stops(), **filters_state()})

    async def delete_place(request):
        d.dedup.geo.delete(int((await request.json())["id"]))
        return web.json_response({"would_stop": place_stops(), **filters_state()})

    async def place_topic(request):
        body = await request.json()
        d.dedup.geo.set_topic(int(body["topic_id"]), bool(body["on"]))
        return web.json_response(filters_state())

    async def place_preview(request):
        return web.json_response({"posts": d.dedup.geo.preview()})

    async def route(request):
        body = await request.json()
        source_id = int(body["source_id"])
        topic_id = body.get("topic_id")
        if topic_id is None:
            d.store.remove_route(source_id)
            return web.json_response({"ok": True})
        topic = d.store.topic_by_id(int(topic_id))
        if not topic:
            return web.json_response({"error": "no such topic"}, status=404)
        entity = await d.client.get_entity(source_id)
        if isinstance(entity, Channel) and entity.left:
            await d.client(JoinChannelRequest(entity))
        d.store.set_route(source_id, utils.get_display_name(entity), topic)
        await d.archive_and_mute(entity)
        for s in cache["sources"]:
            if s["id"] == source_id:
                s["archived"] = True
        return web.json_response({"ok": True})

    async def new_topic(request):
        name = str((await request.json()).get("name", "")).strip()
        if not name:
            return web.json_response({"error": "name is empty"}, status=400)
        if d.store.topic(name):
            return web.json_response({"error": "topic exists"}, status=409)
        chat_id = await d.create_group(name, f"Агрегатор новин: {name}")
        topic = d.store.add_topic(name, chat_id)
        return web.json_response({"id": topic.id})

    photos: dict[int, str | None] = {}  # chat_id -> data URL, so the page doesn't refetch

    async def topic_photo(request):
        topic = d.store.topic_by_id(int(request.query["id"]))
        if not topic:
            return web.json_response({"error": "no such topic"}, status=404)
        if topic.chat_id not in photos:
            data = await d.client.download_profile_photo(topic.chat_id, file=bytes)
            photos[topic.chat_id] = ("data:image/jpeg;base64," + base64.b64encode(data).decode()) if data else None
        return web.json_response({"photo": photos[topic.chat_id]})

    async def set_topic_photo(request):
        body = await request.json()
        topic = d.store.topic_by_id(int(body["id"]))
        if not topic:
            return web.json_response({"error": "no such topic"}, status=404)
        try:
            img = Image.open(io.BytesIO(base64.b64decode(str(body["image"]).split(",", 1)[-1]))).convert("RGB")
        except Exception:
            return web.json_response({"error": "це не картинка"}, status=400)
        side = min(img.size)  # Telegram shows a circle: crop to a centred square
        img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                        (img.width + side) // 2, (img.height + side) // 2)).resize((640, 640))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92)
        raw = buf.getvalue()
        file = await d.client.upload_file(raw, file_name="photo.jpg")
        updates = await d.client(EditPhotoRequest(topic.chat_id, InputChatUploadedPhoto(file)))
        # Drop the "photo changed" service message so the group stays news-only.
        notices = [m.id for m in getattr(updates, "updates", [])
                   for m in [getattr(m, "message", None)]
                   if m is not None and isinstance(getattr(m, "action", None), MessageActionChatEditPhoto)]
        if notices:
            await d.client.delete_messages(topic.chat_id, notices)
        photos[topic.chat_id] = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
        return web.json_response({"photo": photos[topic.chat_id]})

    async def delete_topic(request):
        topic = d.store.topic_by_id(int((await request.json())["id"]))
        if topic:
            d.store.delete_topic(topic)
        return web.json_response({"ok": True})

    async def hide(request):
        body = await request.json()
        d.store.set_hidden(int(body["source_id"]), bool(body.get("hidden", True)))
        return web.json_response({"ok": True})

    async def mute(request):
        body = await request.json()
        source_id = int(body["source_id"])
        on = bool(body.get("muted", True))
        entity = await d.client.get_entity(source_id)
        if on and isinstance(entity, Channel) and entity.left:
            await d.client(JoinChannelRequest(entity))
        await d.set_muted(entity, on)
        for s in cache["sources"]:
            if s["id"] == source_id:
                s["archived"] = on
        return web.json_response({"ok": True})

    async def leave(request):
        source_id = int((await request.json())["source_id"])
        await d.client.delete_dialog(await d.client.get_entity(source_id))
        d.store.remove_route(source_id)
        d.store.set_hidden(source_id, False)
        cache["sources"] = [s for s in cache["sources"] if s["id"] != source_id]
        return web.json_response({"ok": True})

    app = web.Application(middlewares=[auth], client_max_size=20 * 1024 * 1024)  # photo uploads
    async def page(request):
        return web.FileResponse(os.path.join(HERE, "app", "index.html"),
                                headers={"Cache-Control": "no-store"})

    async def health(request):
        return web.json_response({
            "ok": d.client.is_connected(), "started_at": started, "uptime": time.time() - started,
            "rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / RSS_UNIT, 1),
            "last_post": activity[-1]["t"] if activity else None,
            "dedup_mode": dedup_state()["mode"], **today_stats(),
        })

    def today_stats() -> dict:
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        counts = dict(d.dedup.db.execute(
            "SELECT status, COUNT(*) FROM posts WHERE ts>=? GROUP BY status", (midnight,)).fetchall())
        return {"today": {"sent": counts.get("sent", 0) + counts.get("similar", 0),
                          "dup": counts.get("dup", 0) + counts.get("similar", 0),
                          "filtered": counts.get("filtered", 0)}}

    def stats_apart() -> int | None:
        value = d.store.get_setting("stats_apart") or ""
        topic = int(value) if value.isdigit() else None
        return topic if topic in {t.id for t, _ in d.store.topics()} else None

    async def week_stats(request):
        tz = int(request.query.get("tz", 0)) if re.fullmatch(r"-?\d{1,4}", request.query.get("tz", "0")) else 0
        return web.json_response(stats.week(d.dedup.db, stats_apart(), tz))

    async def set_stats(request):
        body = await request.json()
        apart = body.get("apart")
        d.store.set_setting("stats_apart", "" if apart is None else str(int(apart)))
        return web.json_response({"apart": stats_apart()})

    async def logs(request):
        n = min(500, int(request.query.get("lines", 50)))
        path = os.path.join(HERE, "aggregator.log")
        lines = open(path, errors="replace").readlines()[-n:] if os.path.exists(path) else []
        return web.json_response({"lines": [ln.rstrip("\n") for ln in lines]})

    async def restart(request):
        """Exit after answering; launchd / systemd (KeepAlive / Restart=always) starts us again."""
        asyncio.get_running_loop().call_later(0.5, os._exit, 3)
        return web.json_response({"ok": True})

    app.add_routes([
        web.get("/", page),
        web.get("/health", health),
        web.get("/logs", logs),
        web.get("/stats", week_stats),
        web.post("/stats", set_stats),
        web.post("/restart", restart),
        web.get("/state", state),
        web.post("/route", route),
        web.post("/topics", new_topic),
        web.post("/topics/delete", delete_topic),
        web.get("/topics/photo", topic_photo),
        web.post("/topics/photo", set_topic_photo),
        web.post("/hide", hide),
        web.post("/leave", leave),
        web.post("/dedup", set_dedup),
        web.post("/ads", set_ads),
        web.post("/mute", mute),
        web.get("/posts", posts),
        web.post("/posts/keep", keep_post),
        web.post("/examples", add_example),
        web.post("/examples/delete", delete_example),
        web.get("/categories/preview", preview),
        web.post("/categories/update", update_category),
        web.post("/categories/delete", delete_category),
        web.post("/categories/topic", category_topic),
        web.post("/keywords", add_keyword),
        web.get("/places/suggest", place_suggest),
        web.post("/places", add_place),
        web.post("/places/update", update_place),
        web.post("/places/delete", delete_place),
        web.post("/places/topic", place_topic),
        web.get("/places/preview", place_preview),
        web.post("/keywords/delete", delete_keyword),
    ])
    return app


async def start(d: Deps, token: str) -> web.AppRunner:
    runner = web.AppRunner(make_app(d, token), access_log=None)
    await runner.setup()
    # API_HOST: always 127.0.0.1. The Mac app reaches the server through an SSH tunnel.
    host = os.environ.get("API_HOST", "127.0.0.1")
    await web.TCPSite(runner, host, PORT).start()
    log.info("API on http://%s:%s", host, PORT)
    return runner
