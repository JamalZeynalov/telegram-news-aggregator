"""Weekly numbers for the admin's Statistics view, counted from the posts table (kept 7 days)."""

import collections
import sqlite3
import time

from reasons import Kind

WEEK = 7 * 24 * 3600
TOP = 5


def _reason(row: dict, cats: dict[int, str]) -> tuple[str, str]:
    """(group, label) for a filtered post."""
    kind, detail = row["reason_kind"], row["reason_detail"] or ""
    if kind == Kind.REMOVED:
        return "manual", "Прибрано вручну"
    if kind == Kind.AD:
        return "ads", "Реклама за посиланнями"
    if kind == Kind.CATEGORY:
        return "cat", cats.get(row["filter_cat"], detail or "Видалена категорія")
    if kind == Kind.PLACE:
        return "geo", detail
    if kind == Kind.KEYWORD:
        return "kw", detail
    return "other", (row["reason"] or "")[:40] or "Без причини"


def _block(rows: list[dict], cats: dict[int, str], tz_offset: int, now: float) -> dict:
    status = collections.Counter(r["status"] for r in rows)
    reasons: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in rows:
        if r["status"] == "filtered":
            group, label = _reason(r, cats)
            reasons[group][label] += 1

    replaced = sum(1 for r in rows if r["reason_kind"] in (Kind.REPLACED, Kind.PHOTO_VERSION))
    cross = sum(1 for r in rows if r["status"] == "dup" and r["orig_topic"] is not None
                and r["orig_topic"] != r["topic_id"])

    by_source: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in rows:
        c = by_source[r["source_title"]]
        c["total"] += 1
        if r["status"] == "filtered":
            c["filtered"] += 1
        elif r["status"] == "dup":
            c["dup"] += 1
    sources = sorted(({"title": t, **c} for t, c in by_source.items() if c["filtered"] + c["dup"]),
                     key=lambda s: (-(s.get("filtered", 0) + s.get("dup", 0)), s["title"]))[:TOP]

    # Days in the viewer's time zone, oldest first, all 7 even when empty.
    day = lambda ts: int((ts - tz_offset * 60) // 86400)
    today = day(now)
    days = {today - i: collections.Counter() for i in range(6, -1, -1)}
    for r in rows:
        if (d := day(r["ts"])) in days:
            days[d]["dup" if r["status"] == "dup" else "filtered" if r["status"] == "filtered" else "sent"] += 1

    return {
        "total": len(rows),
        "sent": status["sent"] + status["similar"],
        "filtered": status["filtered"],
        "dup": status["dup"],
        "reasons": {g: [{"label": k, "n": n} for k, n in c.most_common()] for g, c in reasons.items()},
        "released": sum(1 for r in rows if r["reason_kind"] == Kind.RELEASED),
        "dups": {"hidden": status["dup"], "similar": status["similar"], "cross": cross, "replaced": replaced},
        "sources": [{"title": s["title"], "total": s["total"], "filtered": s.get("filtered", 0),
                     "dup": s.get("dup", 0)} for s in sources],
        "days": [{"day": (d * 86400 + tz_offset * 60), **{k: c[k] for k in ("sent", "filtered", "dup")}}
                 for d, c in days.items()],
    }


def day_start(now: float, tz_offset: int) -> float:
    """When the viewer's day began. tz_offset: JS getTimezoneOffset(), minutes (UTC minus local)."""
    return (now - tz_offset * 60) // 86400 * 86400 + tz_offset * 60


def week(db: sqlite3.Connection, apart: int | None, tz_offset: int = 0) -> dict:
    """tz_offset: JS getTimezoneOffset() of the viewer, minutes (UTC minus local)."""
    now = time.time()
    cur = db.execute(
        """SELECT p.ts, p.topic_id, p.source_title, p.status, p.reason, p.reason_kind, p.reason_detail,
                  p.filter_cat, o.topic_id AS orig_topic
           FROM posts p LEFT JOIN posts o ON o.id = p.dup_of
           WHERE p.ts >= ?""", (now - WEEK,))
    names = [c[0] for c in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]
    cats = dict(db.execute("SELECT id, name FROM categories").fetchall())
    since = min((r["ts"] for r in rows), default=now)
    out = {"since": since, "apart": apart,
           "scopes": {"all": _block(rows, cats, tz_offset, now)}}
    if apart is not None:
        out["scopes"]["rest"] = _block([r for r in rows if r["topic_id"] != apart], cats, tz_offset, now)
        out["scopes"]["apart"] = _block([r for r in rows if r["topic_id"] == apart], cats, tz_offset, now)
    return out
