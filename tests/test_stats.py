import time

import reasons
import stats
from reasons import Kind, Reason

RADAR = 7


def add(d, topic, status="sent", reason: Reason | None = None, source="Канал", **kw):
    d.db.execute(
        """INSERT INTO posts (topic_id, ts, source_id, source_title, source_link, fwd_chat, fwd_msg, status,
                              reason, reason_kind, reason_detail, filter_cat, dup_of, ad_targets)
           VALUES (?, ?, 1, ?, '', 0, 0, ?, ?, ?, ?, ?, ?, ?)""",
        (topic, kw.get("ts", time.time()), source, status, reason and reason.text,
         reason and reason.kind.value, reason and reason.detail, reason and reason.category_id,
         kw.get("dup_of"), kw.get("ad_targets")))
    return d.db.execute("SELECT last_insert_rowid()").fetchone()[0]


def test_counts_statuses_and_reasons(dedup):
    cat = dedup.category_id("Тривоги")
    original = add(dedup, 1)
    add(dedup, 1, "similar", Reason.similar("А", 0.85))
    add(dedup, 2, "dup", Reason.dup("А", 0.9), dup_of=original)
    add(dedup, RADAR, "filtered", Reason.place("Харківщина"), source="Радар")
    add(dedup, RADAR, "filtered", Reason.place("Харківщина"), source="Радар")
    add(dedup, 1, "filtered", Reason.keyword("казино"))
    add(dedup, 1, "filtered", Reason.category("Тривоги", 0.9, cat))
    add(dedup, 1, "filtered", Reason.ad("запрошення в канал +x"), ad_targets="+x")
    add(dedup, 1, "filtered", reasons.REMOVED)
    add(dedup, 1, "sent", reasons.RELEASED)

    week = stats.week(dedup.db, apart=None)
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


def test_posts_stored_before_reason_kinds_are_migrated(dedup):
    for text in ("локація «Сумщина»", "прибрано з групи вручну", "замінив той самий пост без фото"):
        dedup.db.execute("INSERT INTO posts (topic_id, ts, source_id, source_title, source_link, fwd_chat,"
                         " fwd_msg, status, reason) VALUES (1, ?, 1, 'К', '', 0, 0, 'filtered', ?)",
                         (time.time(), text))
    dedup.migrate_reason_kinds()
    kinds = dedup.db.execute("SELECT reason_kind, reason_detail FROM posts ORDER BY id").fetchall()
    assert kinds == [(Kind.PLACE, "Сумщина"), (Kind.REMOVED, ""), (Kind.PHOTO_VERSION, "")]


def test_a_topic_apart(dedup):
    add(dedup, 1)
    add(dedup, RADAR, "filtered", Reason.place("Сумщина"))
    week = stats.week(dedup.db, apart=RADAR)
    assert week["scopes"]["rest"]["total"] == 1
    assert week["scopes"]["apart"]["filtered"] == 1


def test_older_posts_are_left_out(dedup):
    add(dedup, 1, ts=time.time() - stats.WEEK - 60)
    assert stats.week(dedup.db, apart=None)["scopes"]["all"]["total"] == 0


def test_days_follow_the_viewer_time_zone(dedup):
    # 23:30 UTC is the next day in Kyiv (UTC+2, getTimezoneOffset = -120).
    now = time.time()
    midnight_utc = now - now % 86400
    add(dedup, 1, ts=midnight_utc - 30 * 60)
    utc = stats.week(dedup.db, None, tz_offset=0)["scopes"]["all"]["days"]
    kyiv = stats.week(dedup.db, None, tz_offset=-120)["scopes"]["all"]["days"]
    assert utc[-2]["sent"] == 1
    assert kyiv[-1]["sent"] == 1
