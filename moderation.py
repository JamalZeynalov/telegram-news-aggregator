"""What you do with a post in the admin: teach a filter from it, release it, take it out of the group."""

import logging
from typing import Protocol

from delivery import Incoming, album_size
from filters import Filters
from geo import Places
from posts import Posts
from settings import Settings
from storage import Storage

log = logging.getLogger("moderation")


class NotFound(Exception):
    pass


class Gateway(Protocol):
    """What moderation needs from Telegram (telegram_io.Telegram)."""

    async def forward(self, chat_id: int, post: Incoming) -> int: ...

    async def unforward(self, chat_id: int, msg_id: int, size: int = 1) -> None: ...

    async def fetch(self, source_id: int, msg_ids: list[int]) -> Incoming: ...

    async def text_of(self, link: str) -> str: ...


class Moderation:
    def __init__(self, store: Storage, posts: Posts, filters: Filters, places: Places, settings: Settings,
                 gateway: Gateway):
        self.store = store
        self.posts = posts
        self.filters = filters
        self.places = places
        self.settings = settings
        self.gateway = gateway

    async def teach(self, category: int | str, polarity: str, *, post_id: int | None = None,
                    link: str | None = None, text: str = "") -> tuple[int, bool]:
        """Add an example to a category (made if new). A blocked post leaves its group.
        Returns (category id, whether the post left the group)."""
        cid = category if isinstance(category, int) else self.filters.category_id(category)
        polarity = "keep" if polarity == "keep" else "block"
        if post_id:
            text = (self.posts.post(post_id) or {}).get("text") or ""
        elif link:
            text = await self.gateway.text_of(link)
        await self.filters.add_example(cid, polarity, text)
        removed = bool(post_id) and polarity == "block" and await self.drop_from_group(post_id)
        if removed:
            self.posts.mark_removed(post_id, cid)
        return cid, removed

    async def release(self, post_id: int) -> None:
        """A stopped post was important: teach its category, trust its links, forward it now."""
        post = self.posts.post(post_id)
        if not post:
            raise NotFound("пост не знайдено")
        if post["filter_cat"] and post["text"]:
            await self.filters.add_example(post["filter_cat"], "keep", post["text"])
        if post["ad_targets"]:  # not an ad: never flag these links again
            self.settings.allow_ads(post["ad_targets"].split(","))
        topic = self.store.topic_by_id(post["topic_id"])
        if not topic:
            raise ValueError("тему цього поста видалено")
        ids = [int(x) for x in (post["src_msgs"] or "").split(",") if x]
        if not ids:
            raise ValueError("пост збережено до оновлення, переслати не можу")
        fwd = await self.gateway.forward(topic.chat_id, await self.gateway.fetch(post["source_id"], ids))
        self.posts.mark_sent(post_id, fwd)

    async def stop_place(self, name: str, kind: str, stems: str = "", post_id: int | None = None) -> tuple[int, bool]:
        """Add a place to the block or allow list. A post it came from leaves its group if blocked."""
        pid = self.places.add(name, kind, stems)
        removed = bool(post_id) and kind == "block" and await self.drop_from_group(post_id)
        if removed:
            self.posts.mark_removed(post_id, None)
        return pid, removed

    async def drop_from_group(self, post_id: int) -> bool:
        """You marked a forwarded post as unwanted: delete the bot's copy, keep it here."""
        post = self.posts.post(post_id)
        if not (post and post["status"] in ("sent", "similar") and post["fwd_msg"]):
            return False
        try:
            await self.gateway.unforward(post["fwd_chat"], post["fwd_msg"], album_size(post["src_msgs"]))
        except Exception:
            log.exception("could not delete the forwarded copy")
            return False
        return True

    # ---------- what a filter would stop among recent posts ----------

    def category_preview(self, cid: int, threshold: float | None = None) -> list[dict]:
        return self.filters.preview(cid, self.posts.with_vectors(), threshold)

    def place_preview(self) -> list[dict]:
        return self.places.preview(self.posts.texts_in(self.places.topics()))
