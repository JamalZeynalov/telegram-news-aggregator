"""Ad / cross-promo detection from links and markers, no AI.

News posts link to a specific post or article ("t.me/chan/123", "suspilne.media/...")
and sign with their own @channel. Promo posts send you to *another* channel or bot
as a whole ("t.me/plt_memes", "@plt_memes", "t.me/+invite"), often with little text
around the link, ad markers ("#реклама", "промокод") or URL buttons.
"""
import re
from dataclasses import dataclass, field

from telethon.tl.types import (MessageEntityMention, MessageEntityMentionName,
                               MessageEntityTextUrl, MessageEntityUrl)

THRESHOLD = 1.0  # sum of signal weights at which a post counts as an ad

MARKERS = re.compile(
    r"#реклам|#ad\b|#промо|\bреклама\b|на правах реклами|партнерськ|промокод|\berid\b|"
    r"переходь\w* за посиланням|підписуй\w*|підпишись|приєднуй\w*|долучай\w*|"
    r"переходь\w* в канал|переходь\w* на канал|в нашому каналі|у нашому каналі|"
    r"подпис\w+|переходи|розіграш|розыгрыш|кешбек|казино|букмекер|"
    r"заробі?т|заработ",
    re.I)
# Words only ads use. A long post with links but none of these is news citing its sources.
STRONG = re.compile(r"#реклам|#ad\b|#промо|\bреклама\b|на правах реклами|партнерськ|промокод|\berid\b|"
                    r"розіграш|розыгрыш|казино|букмекер", re.I)
LONG_POST = 800  # characters without spaces
TG_LINK = re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/([^\s?#]+)", re.I)


@dataclass
class Verdict:
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    targets: set[str] = field(default_factory=set)  # promoted @usernames / invite links

    @property
    def is_ad(self) -> bool:
        return self.score >= THRESHOLD

    def add(self, weight: float, reason: str) -> None:
        self.score += weight
        self.reasons.append(reason)

    def summary(self) -> str:
        return ", ".join(self.reasons)


def _tg_target(url: str) -> tuple[str, bool] | None:
    """('name' or '+invite', is_whole_channel) for a Telegram link, None for other sites."""
    m = TG_LINK.match(url.strip())
    if not m:
        return None
    parts = [p for p in m.group(1).split("/") if p]
    if not parts:
        return None
    head = parts[0]
    if head.startswith("+") or head.lower() in ("joinchat", "addlist"):
        return "+" + (parts[1] if head.lower() in ("joinchat", "addlist") and len(parts) > 1 else head.lstrip("+")), True
    if head.lower() in ("c", "s") and len(parts) > 1:  # t.me/c/<id>/<msg>, t.me/s/<name>
        return parts[1].lower(), len(parts) < 3
    whole = len(parts) == 1 or not parts[1].isdigit()
    return head.lower(), whole


def _norm_line(line: str) -> str:
    return re.sub(r"\W+", " ", line.lower()).strip()


@dataclass
class Features:
    lines: list[str]                 # non-empty text lines
    targets: dict[str, int]          # promoted target -> characters of link text
    buttons: int
    referral: bool
    anchors: dict[str, set[str]] = field(default_factory=dict)  # target -> texts the link sits on


def _base(name: str) -> str:
    return re.sub(r"_|bot$", "", name.lower().lstrip("@"))


def is_own(name: str, own: str) -> bool:
    """The channel's own account or its own bot: @huyovykharkivbot for @huyovy_kharkiv."""
    a, b = _base(name), _base(own)
    return bool(a and b) and (a == b or (len(min(a, b, key=len)) >= 5 and (a.startswith(b) or b.startswith(a))))


def features(messages, own_username: str | None) -> Features:
    own = (own_username or "").lower()
    text = "\n".join(m.message or "" for m in messages)
    targets: dict[str, int] = {}
    anchors: dict[str, set[str]] = {}
    buttons, referral = 0, False
    for m in messages:
        for ent, ent_text in (m.get_entities_text() or []):
            if isinstance(ent, MessageEntityMention):
                name = ent_text.lstrip("@").lower()
                if not is_own(name, own):
                    targets.setdefault("@" + name, 0)
                    anchors.setdefault("@" + name, set()).add(_norm_line(ent_text))
                continue
            url = ent.url if isinstance(ent, MessageEntityTextUrl) else ent_text if isinstance(ent, MessageEntityUrl) else None
            if not url:
                continue
            tg = _tg_target(url)
            if tg:
                name, whole = tg
                if whole and not is_own(name, own):
                    key = name if name.startswith("+") else "@" + name
                    targets[key] = targets.get(key, 0) + (len(ent_text) if isinstance(ent, MessageEntityTextUrl) else 0)
                    anchors.setdefault(key, set()).add(_norm_line(ent_text))
            elif re.search(r"[?&](ref|utm_campaign|aff|partner|promo)=", url, re.I):
                referral = True
        for row in (m.buttons or []):
            buttons += sum(bool(getattr(b, "url", None)) for b in row)
    return Features([l for l in text.splitlines() if l.strip()], targets, buttons, referral, anchors)


class Footers:
    """Learns each source's signature: lines, links and buttons it repeats in most posts
    ("➡Підписатися" with an invite to itself, "Реклама: @admin"). Those aren't ads."""

    # A line is a footer when it's in 30% of posts; a link when it's in at least 3:
    # alert channels link a different regional channel each time.
    SHARE, LINK_SHARE, LINK_MIN, MIN_POSTS, KEEP = 0.3, 0.0, 3, 8, 60

    def __init__(self):
        self.seen: dict[int, list[Features]] = {}

    def known(self, source_id: int) -> bool:
        return len(self.seen.get(source_id, [])) >= self.MIN_POSTS

    def learn(self, source_id: int, f: Features) -> None:
        posts = self.seen.setdefault(source_id, [])
        posts.append(f)
        del posts[:-self.KEEP]

    def footer(self, source_id: int) -> tuple[set[str], set[str], bool]:
        posts = self.seen.get(source_id, [])
        if len(posts) < self.MIN_POSTS:
            return set(), set(), False
        need = max(2, self.SHARE * len(posts))
        lines, targets = {}, {}
        for f in posts:
            for l in {_norm_line(l) for l in f.lines}:
                lines[l] = lines.get(l, 0) + 1
            for t in f.targets:
                targets[t] = targets.get(t, 0) + 1
        return ({l for l, n in lines.items() if n >= need and l},
                {t for t, n in targets.items() if n >= max(self.LINK_MIN, self.LINK_SHARE * len(posts))},
                sum(f.buttons > 0 for f in posts) >= need)


def check(f: Features, footer: tuple[set[str], set[str], bool] = (set(), set(), False),
          allowed: set[str] = frozenset()) -> Verdict:
    """Scores one post (an album counts as one) against its source's footer."""
    foot_lines, foot_targets, foot_buttons = footer
    allowed = {"@" + a.lower().lstrip("@") if not a.startswith("+") else a for a in allowed}
    v = Verdict()
    body = [l for l in f.lines if _norm_line(l) not in foot_lines]
    text = "\n".join(body)
    promo = {t: n for t, n in f.targets.items() if t not in foot_targets and t not in allowed}
    # News crediting its source in the last line: "Радіо Свобода. Підписуйтесь" with a link on it.
    last = _norm_line(body[-1]) if body else ""
    rest = "\n".join(body[:-1])
    credit = (bool(promo) and len(body) > 1 and len(re.sub(r"\s+", "", rest)) >= 200 and len(last) <= 80
              and not MARKERS.search(rest) and not re.search(r"канал|channel", rest, re.I)
              and all(f.anchors.get(t) and all(a and a in last for a in f.anchors[t]) for t in promo))
    if credit:
        text = rest
        v.add(0.3, "посилання на джерело " + ", ".join(sorted(promo)[:3]))
        promo = {}
    if promo:
        v.targets = set(promo)
        invite = any(t.startswith("+") for t in promo)
        v.add(1.0 if invite else 0.8, ("запрошення в канал " if invite else "реклама ") + ", ".join(sorted(promo)[:3]))
        if any(t.endswith("bot") for t in promo):
            v.add(0.3, "посилання на бота")
        if len(re.sub(r"\s+", "", text)) < 160:
            v.add(0.4, "короткий пост навколо посилання")
        if text and sum(promo.values()) / max(len(text), 1) > 0.4:
            v.add(0.4, "посилання займає більшу частину тексту")
    if f.referral:
        v.add(0.6, "реферальне посилання")
    marker = MARKERS.search(text)
    if marker:
        v.add(0.6, f"слово «{marker.group(0).lower()}»")
    if f.buttons and not foot_buttons:
        v.add(0.4, "кнопки з посиланнями")
    if len(re.sub(r"\s+", "", text)) >= LONG_POST and not STRONG.search(text) and v.is_ad:
        v.score = min(v.score, THRESHOLD - 0.1)
        v.reasons.append("довгий пост без рекламних слів")
    return v
