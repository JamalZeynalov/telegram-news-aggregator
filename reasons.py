"""Why a post was stopped, hidden, or forwarded in a special way.

A post stores its reason twice: as kind + detail, which statistics count, and as text,
which the admin page shows. The page's English phrase list knows these exact texts.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class Kind(StrEnum):
    # stopped (status "filtered")
    KEYWORD = "keyword"
    PLACE = "place"
    CATEGORY = "category"
    AD = "ad"
    REMOVED = "removed"              # you took a forwarded post out of its group
    FAILED = "failed"                # Telegram refused to forward it; "✅ Це важливе" tries again
    # duplicates
    DUP = "dup"                      # hidden
    SIMILAR = "similar"              # forwarded anyway, flagged
    REPLACED = "replaced"            # the same post came again with a photo
    # forwarded
    RELEASED = "released"            # you forwarded a stopped post
    PHOTO_VERSION = "photo_version"  # replaced the same post without a photo


@dataclass(frozen=True)
class Reason:
    kind: Kind
    detail: str = ""                 # keyword, place, category or source; the ad signals
    score: float | None = None
    category_id: int | None = None

    @classmethod
    def keyword(cls, word: str) -> "Reason":
        return cls(Kind.KEYWORD, word, 1.0)

    @classmethod
    def place(cls, name: str) -> "Reason":
        return cls(Kind.PLACE, name, 1.0)

    @classmethod
    def category(cls, name: str, score: float, category_id: int) -> "Reason":
        return cls(Kind.CATEGORY, name, score, category_id)

    @classmethod
    def ad(cls, signals: str) -> "Reason":
        return cls(Kind.AD, signals)

    @classmethod
    def failed(cls, error: str) -> "Reason":
        return cls(Kind.FAILED, error[:200])

    @classmethod
    def dup(cls, source: str, score: float) -> "Reason":
        return cls(Kind.DUP, source, score)

    @classmethod
    def similar(cls, source: str, score: float) -> "Reason":
        return cls(Kind.SIMILAR, source, score)

    @property
    def text(self) -> str:
        pct = f"{self.score:.0%}" if self.score is not None else ""
        return {
            Kind.KEYWORD: f"ключове слово «{self.detail}»",
            Kind.PLACE: f"локація «{self.detail}»",
            Kind.CATEGORY: f"категорія «{self.detail}» ({pct})",
            Kind.AD: f"реклама: {self.detail}",
            Kind.REMOVED: "прибрано з групи вручну",
            Kind.FAILED: f"не вдалося переслати: {self.detail}",
            Kind.DUP: f"як у «{self.detail}» ({pct})",
            Kind.SIMILAR: f"схоже на «{self.detail}» ({pct})",
            Kind.REPLACED: "замінено тим самим постом з фото",
            Kind.RELEASED: "переслано вручну",
            Kind.PHOTO_VERSION: "замінив той самий пост без фото",
        }[self.kind]


REMOVED = Reason(Kind.REMOVED)
REPLACED = Reason(Kind.REPLACED, score=1.0)
RELEASED = Reason(Kind.RELEASED)
PHOTO_VERSION = Reason(Kind.PHOTO_VERSION)

_LEGACY = [
    (re.compile(r"^ключове слово «(.+)»$"), Kind.KEYWORD),
    (re.compile(r"^локація «(.+)»$"), Kind.PLACE),
    (re.compile(r"^категорія «(.+)» \(\d+%\)$"), Kind.CATEGORY),
    (re.compile(r"^реклама: (.*)$", re.S), Kind.AD),
    (re.compile(r"^як у «(.+)» \(\d+%\)$"), Kind.DUP),
    (re.compile(r"^схоже на «(.+)» \(\d+%\)$"), Kind.SIMILAR),
]
_LEGACY_FIXED = {r.text: r.kind for r in (REMOVED, REPLACED, RELEASED, PHOTO_VERSION)} | {
    "замінено версією з відео": Kind.REPLACED,  # an older version wrote this when media came by an edit
}


def parse_legacy(text: str | None) -> tuple[Kind, str] | None:
    """(kind, detail) of a reason stored as text only, before posts had reason_kind."""
    if not text:
        return None
    if text in _LEGACY_FIXED:
        return _LEGACY_FIXED[text], ""
    for pattern, kind in _LEGACY:
        if m := pattern.match(text):
            return kind, m.group(1)
    return None
