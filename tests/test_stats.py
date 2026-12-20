import time

import reasons
import stats
from reasons import Reason

RADAR = 7


def add(db, topic, status="sent", reason: Reason | None = None, source="Канал", **kw):
    db.execute(
        """INSERT INTO posts (topic_id, ts, source_id, source_title, source_link, fwd_chat, fwd_msg, status,
                              reason, reason_kind, reason_detail, filter_cat, dup_of, ad_targets)
           VALUES (?, ?, 1, ?, '', 0, 0, ?, ?, ?, ?, ?, ?, ?)""",
        (topic, kw.get("ts", time.time()), source, status, reason and reason.text,
         reason and reason.kind.value, reason and reason.detail, reason and reason.category_id,
         kw.get("dup_of"), kw.get("ad_targets")))
    return db.execute("SELECT last_insert_rowid()").fetchone()[0]


def test_counts_statuses_and_reasons(db, filters):
    cat = filters.category_id("Тривоги")
    original = add(db, 1)
    add(db, 1, "similar", Reason.similar("А", 0.85))
    add(db, 2, "dup", Reason.dup("А", 0.9), dup_of=original)
    add(db, RADAR, "filtered", Reason.place("Харківщина"), source="Радар")
    add(db, RADAR, "filtered", Reason.place("Харківщина"), source="Радар")
    add(db, 1, "filtered", Reason.keyword("казино"))
    add(db, 1, "filtered", Reason.category("Тривоги", 0.9, cat))
    add(db, 1, "filtered", Reason.ad("запрошення в канал +x"), ad_targets="+x")
    add(db, 1, "filtered", reasons.REMOVED)
    add(db, 1, "sent", reasons.RELEASED)

    week = stats.week(db, apart=None)
    all_ = week["scopes"]["all"]
    assert (all_["total"], all_["sent"], all_["filtered"], all_["dup"]) == (10, 3, 6, 1)
    assert all_["reasons"]["geo"] == [{"label": "Харківщина", "n": 2}]
    assert all_["reasons"]["kw"] == [{"label": "казино", "n": 1}]
    assert all_["reasons"]["cat"] == [{"label": "Тривоги", "n": 1}]
    assert all_["reasons"]["ads"] == [{"label": "Реклама за посиланнями", "n": 1}]
    assert all_["reasons"]["manual"] == [{"label": "Прибрано вручну", "n": 1}]
    assert all_["released"] == 1
    assert all_["dups"] == {"hidden": 1, "similar": 1, "cross": 1, "replaced": 0}
    assert all_["sources"] == [{"title": "Канал", "total": 8, "filtered": 4, "dup": 1},
                               {"title": "Радар", "total": 2, "filtered": 2, "dup": 0}]
    assert sum(d["sent"] + d["filtered"] + d["dup"] for d in all_["days"]) == 10
    assert len(all_["days"]) == 7


def test_a_topic_apart(db):
    add(db, 1)
    add(db, RADAR, "filtered", Reason.place("Сумщина"))
    week = stats.week(db, apart=RADAR)
    assert week["scopes"]["rest"]["total"] == 1
    assert week["scopes"]["apart"]["filtered"] == 1


def test_older_posts_are_left_out(db):
    add(db, 1, ts=time.time() - stats.WEEK - 60)
    assert stats.week(db, apart=None)["scopes"]["all"]["total"] == 0


def test_days_follow_the_viewer_time_zone(db):
    # 23:30 UTC is the next day in Kyiv (UTC+2, getTimezoneOffset = -120).
    now = time.time()
    midnight_utc = now - now % 86400
    add(db, 1, ts=midnight_utc - 30 * 60)
    utc = stats.week(db, None, tz_offset=0)["scopes"]["all"]["days"]
    kyiv = stats.week(db, None, tz_offset=-120)["scopes"]["all"]["days"]
    assert utc[-2]["sent"] == 1
    assert kyiv[-1]["sent"] == 1


def test_day_start_is_the_viewers_midnight():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc).timestamp()
    kyiv = stats.day_start(now, -120)  # 01:30 on the 21st in Kyiv
    assert kyiv == datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc).timestamp()
    assert stats.day_start(now, 0) == datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()
