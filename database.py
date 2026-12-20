"""The SQLite database: every table, the migrations of older databases and the first-run seed."""

import sqlite3
import time

import geo
import reasons

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

-- a topic is a Telegram group the bot posts into; routes send a source's posts to it
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    chat_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS routes (
    channel_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS hidden (chat_id INTEGER PRIMARY KEY);   -- left out of the admin's lists
CREATE TABLE IF NOT EXISTS muted (chat_id INTEGER PRIMARY KEY);    -- archived, silenced, auto-read

-- every post of the last week, forwarded or not
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    source_id INTEGER NOT NULL,
    source_title TEXT NOT NULL,
    source_link TEXT NOT NULL,
    fwd_chat INTEGER NOT NULL,
    fwd_msg INTEGER NOT NULL,       -- the copy in the group, 0 when there is none
    vector BLOB,
    phash INTEGER,
    text TEXT,
    status TEXT NOT NULL DEFAULT 'sent',   -- sent | similar | dup | filtered
    reason TEXT,                    -- shown in the admin; see reasons.py
    reason_kind TEXT,
    reason_detail TEXT,
    src_msgs TEXT,                  -- the source's message ids, comma-separated (an album has several)
    filter_cat INTEGER,
    dup_of INTEGER,
    score REAL,
    ad_targets TEXT                 -- set (maybe "") when the ad filter stopped the post
);
CREATE INDEX IF NOT EXISTS posts_topic_ts ON posts(topic_id, ts);

-- filters
CREATE TABLE IF NOT EXISTS filters (    -- keywords
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    vector BLOB,
    created REAL NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    threshold REAL NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS examples (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    polarity TEXT NOT NULL,         -- "block": stop posts like this; "keep": let these through
    text TEXT NOT NULL,
    vector BLOB NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS category_off (   -- topics where a category does not apply
    category_id INTEGER NOT NULL,
    topic_id INTEGER NOT NULL,
    PRIMARY KEY (category_id, topic_id)
);
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL,             -- "block": stop posts about it; "allow": always keep
    stems TEXT NOT NULL,            -- comma-separated word starts
    hits INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS place_topics (topic_id INTEGER PRIMARY KEY);   -- where the location filter applies
"""

# Columns that older databases lack: (table, column, declaration).
ADDED_LATER = [
    ("posts", "text", "TEXT"),
    ("posts", "status", "TEXT NOT NULL DEFAULT 'sent'"),
    ("posts", "reason", "TEXT"),
    ("posts", "src_msgs", "TEXT"),
    ("posts", "filter_cat", "INTEGER"),
    ("posts", "dup_of", "INTEGER"),
    ("posts", "score", "REAL"),
    ("posts", "ad_targets", "TEXT"),
    ("posts", "reason_kind", "TEXT"),
    ("posts", "reason_detail", "TEXT"),
]


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    first_run = not _has_table(db, "places")
    db.executescript(SCHEMA)
    _add_missing_columns(db)
    _migrate_reason_kinds(db)
    if first_run:
        _seed_places(db)
    db.commit()
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _add_missing_columns(db: sqlite3.Connection) -> None:
    for table, column, decl in ADDED_LATER:
        if column not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _migrate_reason_kinds(db: sqlite3.Connection) -> None:
    """Posts stored before reason_kind existed: read the kind back from the reason text."""
    rows = db.execute("SELECT id, reason FROM posts WHERE reason IS NOT NULL AND reason_kind IS NULL").fetchall()
    for post_id, text in rows:
        if parsed := reasons.parse_legacy(text):
            db.execute("UPDATE posts SET reason_kind=?, reason_detail=? WHERE id=?",
                       (parsed[0].value, parsed[1], post_id))


def _seed_places(db: sqlite3.Connection) -> None:
    """The starting list of places; afterwards the admin page owns it."""
    now = time.time()
    db.executemany("INSERT OR IGNORE INTO places (name, kind, stems, created) VALUES (?, ?, ?, ?)",
                   [(n, k, ", ".join(geo.parse_stems(s)), now) for n, k, s in geo.DEFAULT_PLACES])
    radar = db.execute("SELECT id FROM topics WHERE name=? COLLATE NOCASE", (geo.DEFAULT_TOPIC,)).fetchone()
    if radar:
        db.execute("INSERT OR IGNORE INTO place_topics VALUES (?)", (radar[0],))
