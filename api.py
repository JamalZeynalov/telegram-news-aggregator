"""Local HTTP API for the desktop app (127.0.0.1 only, token-protected).

GET  /state            topics, every channel/group you're in, recent activity
POST /route            {"source_id": int, "topic_id": int | null}
POST /topics           {"name": str}          creates a Telegram group + topic
POST /topics/delete    {"id": int}            the Telegram group stays
POST /hide             {"source_id": int, "hidden": bool}   hide from the app only
POST /leave            {"source_id": int}     leave the channel/group in Telegram
POST /mute             {"source_id": int, "muted": bool}    archive, silence, auto-read
GET  /posts            recent posts (sent, flagged, filtered) and the filters
POST /filters          {"kind": "keyword", "text": str} | {"kind": "semantic", "post_id" | "link" | "text": ...}
POST /filters/delete   {"id": int}
POST /dedup            {"mode": off|shadow|on, "threshold": 0.5..0.99, "filter_threshold": 0.3..0.95}
"""

import collections
import re
import logging
import os
import secrets
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import numpy as np
from aiohttp import web
from telethon import TelegramClient, utils
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.types import Channel

import dedup
from storage import Storage

log = logging.getLogger("api")
PORT = 8765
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
                and dlg.id not in own and getattr(dlg.entity, "username", None) != d.bot
            ]
            cache["at"] = time.time()
        routes, hidden, muted = d.store.route_map(), d.store.hidden_ids(), d.store.muted_ids()
        return [{**s, "topic_id": routes.get(s["id"]), "hidden": s["id"] in hidden,
                 "muted": s["id"] in muted}
                for s in cache["sources"]]

    @web.middleware
    async def auth(request, handler):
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
            "filter_threshold": filter_threshold(),
        }

    def filter_threshold() -> float:
        return float(d.store.get_setting("filter_threshold") or dedup.DEFAULT_FILTER_THRESHOLD)

    async def set_dedup(request):
        body = await request.json()
        if "mode" in body:
            if body["mode"] not in dedup.MODES:
                return web.json_response({"error": "bad mode"}, status=400)
            d.store.set_setting("dedup_mode", body["mode"])
        if "threshold" in body:
            d.store.set_setting("dedup_threshold", str(min(0.99, max(0.5, float(body["threshold"])))))
        if "filter_threshold" in body:
            d.store.set_setting("filter_threshold",
                                str(min(0.95, max(0.3, float(body["filter_threshold"])))))
        return web.json_response(dedup_state())

    async def posts(request):
        return web.json_response({"posts": d.dedup.recent_posts(), "filters": d.dedup.filters(),
                                  "dedup": dedup_state()})

    async def text_from_link(link: str) -> str:
        m = re.search(r"t\.me/(?:c/(\d+)|([A-Za-z0-9_]{4,}))/(?:\d+/)?(\d+)", link)
        if not m:
            raise ValueError("це не посилання на пост у Telegram")
        chat = int(f"-100{m[1]}") if m[1] else m[2]
        msg = await d.client.get_messages(chat, ids=int(m[3]))
        if not msg or not msg.message:
            raise ValueError("у цьому пості немає тексту")
        return msg.message

    async def add_filter(request):
        body = await request.json()
        try:
            if body.get("kind") == "keyword":
                fid = d.dedup.add_keyword(str(body.get("text", "")))
            else:
                if body.get("post_id"):
                    text = d.dedup.post_text(int(body["post_id"])) or ""
                elif body.get("link"):
                    text = await text_from_link(str(body["link"]))
                else:
                    text = str(body.get("text", ""))
                fid = await d.dedup.add_semantic(text)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        return web.json_response({"id": fid, "would_match": would_match(fid)})

    def would_match(fid: int) -> int:
        """How many of the recent posts this filter would have stopped."""
        row = d.dedup.db.execute("SELECT kind, label, vector FROM filters WHERE id=?", (fid,)).fetchone()
        kind, label, vec = row
        n = 0
        for text, pvec in d.dedup.db.execute("SELECT text, vector FROM posts"):
            if kind == "keyword":
                n += label in (text or "").lower()
            elif pvec is not None:
                n += float(np.frombuffer(vec, np.float32) @ np.frombuffer(pvec, np.float32)) >= filter_threshold()
        return n

    async def delete_filter(request):
        d.dedup.delete_filter(int((await request.json())["id"]))
        return web.json_response({"ok": True})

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

    app = web.Application(middlewares=[auth])
    app.add_routes([
        web.get("/state", state),
        web.post("/route", route),
        web.post("/topics", new_topic),
        web.post("/topics/delete", delete_topic),
        web.post("/hide", hide),
        web.post("/leave", leave),
        web.post("/dedup", set_dedup),
        web.post("/mute", mute),
        web.get("/posts", posts),
        web.post("/filters", add_filter),
        web.post("/filters/delete", delete_filter),
    ])
    return app


async def start(d: Deps, token: str) -> web.AppRunner:
    runner = web.AppRunner(make_app(d, token), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()
    log.info("API on http://127.0.0.1:%s", PORT)
    return runner
