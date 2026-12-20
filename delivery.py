"""A new post in a routed channel: forward it to its topic group, or say why not.

The order of checks: ads, then filters (keywords, places, categories), then the same
channel's text version of a photo post, then duplicates from other channels.
"""

import collections
import logging
import time
from dataclasses import dataclass
from typing import Protocol

import ads
import dedup as dd
import reasons
from dedup import Earlier, Match
from embedder import Embedder
from filters import Filters
from posts import Posts
from reasons import Reason
from settings import Settings
from storage import Topic

log = logging.getLogger("delivery")

MEDIA_EDIT_WINDOW = 10 * 60  # a picture added by editing the post within this time replaces the copy


@dataclass
class Incoming:
    """A post as it came from a channel: one message, or every message of an album."""
    source_id: int
    title: str
    username: str | None
    link: str
    msg_ids: list[int]
    text: str
    bare: bool       # one message without media: some channels add the picture by an edit
    messages: list   # Telegram's messages: only the gateway and the ad check look inside
    chat: object     # the channel as Telegram gave it, for the gateway


class Gateway(Protocol):
    """What delivery needs from Telegram (telegram_io.Telegram)."""

    async def forward(self, chat_id: int, post: Incoming) -> int: ...

    async def unforward(self, chat_id: int, msg_id: int, size: int = 1) -> None: ...

    async def photo(self, post: Incoming) -> bytes | None: ...

    async def history(self, post: Incoming) -> list[list]: ...

    async def mark_read(self, post: Incoming) -> None: ...


@dataclass
class Decision:
    status: str              # sent | similar | dup | filtered
    reason: Reason | None
    score: float | None
    forward: bool


def decide(mode: str, blocked: Reason | None, match: Match | None, repost: Earlier | None) -> Decision:
    """What to do with a post, given what the checks found."""
    if blocked:
        return Decision("filtered", blocked, blocked.score, forward=False)
    if match and mode == "on":  # hidden; shown only in the admin's Duplicates tab
        return Decision("dup", Reason.dup(match.source_title, match.score), match.score, forward=False)
    if match:  # shadow mode: forward anyway, flag it only in the admin
        return Decision("similar", Reason.similar(match.source_title, match.score), match.score, forward=True)
    return Decision("sent", reasons.PHOTO_VERSION if repost else None, None, forward=True)


def album_size(src_msgs: str | None) -> int:
    return max(1, len([x for x in (src_msgs or "").split(",") if x]))


class Delivery:
    def __init__(self, gateway: Gateway, posts: Posts, filters: Filters, embedder: Embedder, settings: Settings):
        self.gateway = gateway
        self.posts = posts
        self.filters = filters
        self.embedder = embedder
        self.settings = settings
        self.footers = ads.Footers()
        self._footers_tried: set[int] = set()
        # Posts forwarded without media, for a few minutes: (source, msg) -> (time, post id, group, copy)
        self._bare: dict[tuple[int, int], tuple[float, int | None, int, int]] = {}
        # What the admin's activity feed shows: dicts with t, source, topic, status, score, like.
        self.activity: collections.deque = collections.deque(maxlen=60)

    async def deliver(self, topic: Topic, post: Incoming) -> None:
        if self.posts.seen(topic.id, post.source_id, post.msg_ids[0]):
            log.info("skip replayed %s #%s", post.title, post.msg_ids[0])
            return
        mode = self.settings.dedup_mode
        sig = dd.Signature(text="")
        ad = match = repost = None
        try:
            ad = await self._ad_verdict(post)
        except Exception:
            log.exception("ad check failed")
        blocked = Reason.ad(ad.summary()) if ad else None
        try:
            sig = await self._signature(post)
            blocked = blocked or self.filters.check(post.text, sig.vector, topic.id)
            if not blocked:
                repost = dd.text_version(self.posts, topic.id, post.source_id, sig)
            if not blocked and not repost and mode != "off":
                match = dd.find(self.posts, topic.id, post.source_id, sig, self.settings.dedup_threshold,
                                self.settings.dedup_recent_threshold, self.settings.dedup_alone)
        except Exception:
            log.exception("dedup check failed")

        decision = decide(mode, blocked, match, repost)
        fwd_id = 0
        if decision.forward:
            try:
                fwd_id = await self.gateway.forward(topic.chat_id, post)
            except Exception as e:  # keep it in the admin, where it can be forwarded again
                log.exception("could not forward %s #%s", post.title, post.msg_ids[0])
                decision = Decision("filtered", Reason.failed(str(e) or type(e).__name__), None, forward=False)
        new_id = None
        try:
            new_id = self.posts.remember(
                topic.id, post.source_id, post.title, post.link, topic.chat_id, fwd_id, sig,
                raw_text=post.text, status=decision.status, reason=decision.reason,
                src_msgs=",".join(map(str, post.msg_ids)), dup_of=match.post_id if match else None,
                score=decision.score, ad_targets=",".join(sorted(ad.targets)) if ad else None)
        except Exception:
            log.exception("could not store the post")
        if fwd_id and post.bare:
            self._bare[(post.source_id, post.msg_ids[0])] = (time.time(), new_id, topic.chat_id, fwd_id)
        if repost and fwd_id:
            await self._replace(repost.id, new_id)

        await self.gateway.mark_read(post)
        reason = decision.reason
        log.info("%s → %s #%s%s", post.title, topic.name, post.msg_ids[0],
                 f" [{decision.status}: {reason.text}]" if reason else "")
        self.activity.append({"t": time.time(), "source": post.title, "topic": topic.name,
                              "status": "" if decision.status == "sent" else decision.status,
                              "score": decision.score, "like": reason and reason.text})

    async def _replace(self, old_id: int, new_id: int | None) -> None:
        """The photo version is in the group now: take the text version out."""
        old = self.posts.post(old_id)
        try:
            await self.gateway.unforward(old["fwd_chat"], old["fwd_msg"], album_size(old["src_msgs"]))
            if new_id:
                self.posts.mark_replaced(old_id, new_id)
        except Exception:
            log.exception("could not remove the post without a photo")

    async def _ad_verdict(self, post: Incoming) -> ads.Verdict | None:
        if not self.settings.ads_enabled:
            return None
        if not self.footers.known(post.source_id) and post.source_id not in self._footers_tried:
            await self._learn_footer(post)
        feats = ads.features(post.messages, post.username)
        verdict = ads.check(feats, self.footers.footer(post.source_id), self.settings.ads_allowed)
        self.footers.learn(post.source_id, feats)
        return verdict if verdict.is_ad else None

    async def _learn_footer(self, post: Incoming) -> None:
        """First post from a source this run: learn its signature from its recent posts."""
        self._footers_tried.add(post.source_id)
        try:
            for messages in await self.gateway.history(post):
                feats = ads.features(messages, post.username)
                if feats.lines:
                    self.footers.learn(post.source_id, feats)
        except Exception:
            log.exception("could not learn the footer of %s", post.source_id)

    async def _signature(self, post: Incoming) -> dd.Signature:
        """What the post is compared by: its cleaned text, the text's vector, the first photo's hash."""
        sig = dd.Signature(text=dd.clean_text(post.text))
        try:
            sig.vector = await self.embedder.embed(sig.text)
        except Exception:
            log.exception("embed failed")
        try:
            image = await self.gateway.photo(post)
            if image:
                sig.phash = dd.phash(image)
        except Exception:
            log.exception("image hash failed")
        return sig

    # ---------- a picture added by an edit ----------

    def awaits_media(self, source_id: int, msg_id: int) -> bool:
        now = time.time()
        for key in [k for k, v in self._bare.items() if now - v[0] > MEDIA_EDIT_WINDOW]:
            del self._bare[key]
        return (source_id, msg_id) in self._bare

    async def media_added(self, topic: Topic, post: Incoming) -> None:
        """The source edited a picture into a post forwarded without one: replace the copy."""
        _, post_id, fwd_chat, old_fwd = self._bare.pop((post.source_id, post.msg_ids[0]))
        try:
            fwd = await self.gateway.forward(topic.chat_id, post)
            await self.gateway.unforward(fwd_chat, old_fwd)
            if post_id:
                self.posts.set_forwarded(post_id, fwd)
            log.info("%s #%s got media by an edit: replaced the copy in %s", post.title, post.msg_ids[0], topic.name)
        except Exception:
            log.exception("could not replace the post that got media by an edit")
