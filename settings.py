"""Typed settings. Every key of the settings table is read, parsed and validated here only."""

import ads
import dedup
from storage import Storage


AD_WORD_KINDS = ("offer", "action")


def _ids(value: str | None) -> set[int]:
    return {int(x) for x in (value or "").split(",") if x.strip()}


def _names(value: str | None) -> set[str]:
    return {x for x in (value or "").split(",") if x}


def _join(items) -> str:
    return ",".join(sorted(map(str, items)))


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, float(value)))


class Settings:
    def __init__(self, store: Storage):
        self._store = store

    def _get(self, key: str) -> str | None:
        return self._store.get_setting(key)

    def _set(self, key: str, value: str) -> None:
        self._store.set_setting(key, value)

    # ---------- duplicates ----------

    @property
    def dedup_mode(self) -> str:
        return self._get("dedup_mode") or dedup.DEFAULT_MODE

    @dedup_mode.setter
    def dedup_mode(self, mode: str) -> None:
        if mode not in dedup.MODES:
            raise ValueError(f"unknown dedup mode: {mode}")
        self._set("dedup_mode", mode)

    @property
    def dedup_threshold(self) -> float:
        return float(self._get("dedup_threshold") or dedup.DEFAULT_THRESHOLD)

    @dedup_threshold.setter
    def dedup_threshold(self, value: float) -> None:
        self._set("dedup_threshold", str(_clamp(value, 0.5, 0.99)))

    @property
    def dedup_recent_threshold(self) -> float:
        return float(self._get("dedup_recent_threshold") or dedup.DEFAULT_RECENT_THRESHOLD)

    @dedup_recent_threshold.setter
    def dedup_recent_threshold(self, value: float) -> None:
        self._set("dedup_recent_threshold", str(_clamp(value, 0.5, 0.99)))

    @property
    def dedup_recent_minutes(self) -> int:
        """Posts this close in time are compared with the recent threshold."""
        return int(self._get("dedup_recent_minutes") or dedup.DEFAULT_RECENT_MINUTES)

    @dedup_recent_minutes.setter
    def dedup_recent_minutes(self, value: int) -> None:
        self._set("dedup_recent_minutes", str(int(_clamp(value, 1, dedup.WINDOW // 60))))

    @property
    def dedup_alone(self) -> set[int]:
        """Topics whose duplicates are looked for only inside the topic (Радар: alerts aren't news)."""
        return _ids(self._get("dedup_alone"))

    def set_dedup_alone(self, topic_id: int, alone: bool) -> None:
        topics = self.dedup_alone
        self._set("dedup_alone", _join(topics | {topic_id} if alone else topics - {topic_id}))

    # ---------- ads ----------

    @property
    def ads_enabled(self) -> bool:
        return (self._get("ads_filter") or "on") == "on"

    @ads_enabled.setter
    def ads_enabled(self, on: bool) -> None:
        self._set("ads_filter", "on" if on else "off")

    @property
    def ads_allowed(self) -> set[str]:
        """Channels and invites that are never ads: "@name" or "+invite"."""
        return _names(self._get("ads_allowed"))

    def allow_ads(self, targets) -> None:
        self._set("ads_allowed", _join(self.ads_allowed | {str(t).strip() for t in targets if str(t).strip()}))

    def disallow_ads(self, target: str) -> None:
        self._set("ads_allowed", _join(self.ads_allowed - {target}))

    @property
    def ad_words(self) -> ads.Words:
        """Word starts of a shop's ad: an offer and a call to buy. The built-in lists until edited."""
        saved = {kind: self._get(f"ads_{kind}_words") for kind in AD_WORD_KINDS}
        return ads.Words(**{k: tuple(w for w in v.split("\n") if w) for k, v in saved.items() if v is not None})

    def _set_ad_words(self, kind: str, change) -> None:
        if kind not in AD_WORD_KINDS:
            raise ValueError(f"unknown word list: {kind}")
        self._set(f"ads_{kind}_words", "\n".join(change(getattr(self.ad_words, kind))))

    def add_ad_word(self, kind: str, word: str) -> None:
        word = " ".join(str(word).lower().split())
        if len(word) < 3:
            raise ValueError("слово має бути від 3 символів")
        self._set_ad_words(kind, lambda words: dict.fromkeys((*words, word)))

    def drop_ad_word(self, kind: str, word: str) -> None:
        self._set_ad_words(kind, lambda words: [w for w in words if w != word])

    # ---------- Telegram plumbing ----------

    @property
    def relay_chat(self) -> int | None:
        """The private channel the bot forwards from."""
        value = self._get("relay_chat")
        return int(value) if value else None

    @relay_chat.setter
    def relay_chat(self, chat_id: int) -> None:
        self._set("relay_chat", str(chat_id))

    @property
    def own_chats(self) -> set[int]:
        """Chats the aggregator itself uses (relay, the old control chat): never sources."""
        return {int(v) for v in (self._get("relay_chat"), self._get("control_chat")) if v}

    @property
    def bot_admin_in(self) -> set[int]:
        """Chats where the bot is already an admin."""
        return _ids(self._get("bot_in"))

    def mark_bot_admin_in(self, chat_id: int) -> None:
        self._set("bot_in", _join(self.bot_admin_in | {chat_id}))

    # ---------- statistics ----------

    def stats_apart(self, topic_ids: set[int]) -> int | None:
        """The topic counted apart, if it still exists."""
        value = self._get("stats_apart") or ""
        topic = int(value) if value.isdigit() else None
        return topic if topic in topic_ids else None

    def set_stats_apart(self, topic_id: int | None) -> None:
        self._set("stats_apart", "" if topic_id is None else str(int(topic_id)))
