import sqlite3

import database
import geo
from reasons import Kind


def test_fresh_database_gets_every_table_and_the_seed(tmp_path):
    db = database.connect(str(tmp_path / "new.db"))
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"settings", "topics", "routes", "posts", "categories", "examples", "places"} <= tables
    assert db.execute("SELECT COUNT(*) FROM places").fetchone()[0] == len(geo.DEFAULT_PLACES)
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_seed_runs_once(tmp_path):
    path = str(tmp_path / "a.db")
    db = database.connect(path)
    db.execute("DELETE FROM places WHERE name='Волинь'")
    db.commit()
    again = database.connect(path)
    assert again.execute("SELECT COUNT(*) FROM places").fetchone()[0] == len(geo.DEFAULT_PLACES) - 1


def test_radar_gets_the_location_filter_when_it_exists_first(tmp_path):
    path = str(tmp_path / "a.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE topics (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,"
                " chat_id INTEGER NOT NULL)")
    old.execute("INSERT INTO topics VALUES (7, 'Радар', -100)")
    old.commit()
    db = database.connect(path)
    assert db.execute("SELECT topic_id FROM place_topics").fetchall() == [(7,)]


def test_old_database_gets_new_columns_and_reason_kinds(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("""CREATE TABLE posts (id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, ts REAL NOT NULL,
                   source_id INTEGER NOT NULL, source_title TEXT NOT NULL, source_link TEXT NOT NULL,
                   fwd_chat INTEGER NOT NULL, fwd_msg INTEGER NOT NULL, note_msg INTEGER, vector BLOB,
                   phash INTEGER, text TEXT, status TEXT NOT NULL DEFAULT 'sent', reason TEXT)""")
    for reason in ("локація «Сумщина»", "прибрано з групи вручну", None, "щось незрозуміле"):
        old.execute("INSERT INTO posts (topic_id, ts, source_id, source_title, source_link, fwd_chat, fwd_msg,"
                    " status, reason) VALUES (1, 0, 1, 'К', '', 0, 0, 'filtered', ?)", (reason,))
    old.commit()

    db = database.connect(path)
    columns = {r[1] for r in db.execute("PRAGMA table_info(posts)")}
    assert {"reason_kind", "reason_detail", "ad_targets", "src_msgs"} <= columns
    kinds = db.execute("SELECT reason_kind, reason_detail FROM posts ORDER BY id").fetchall()
    assert kinds == [(Kind.PLACE, "Сумщина"), (Kind.REMOVED, ""), (None, None), (None, None)]
