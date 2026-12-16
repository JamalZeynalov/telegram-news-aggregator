"""SQLite storage: topics (target groups) and routes (channel → topic)."""

import sqlite3
from dataclasses import dataclass


@dataclass
class Topic:
    id: int
    name: str
    chat_id: int


class Storage:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS topics (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                chat_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS hidden (chat_id INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS muted (chat_id INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS routes (
                channel_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE
            );
            """
        )
        self.db.execute("PRAGMA foreign_keys = ON")

    # settings
    def get_setting(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
        self.db.commit()

    # topics
    def add_topic(self, name: str, chat_id: int) -> Topic:
        cur = self.db.execute(
            "INSERT INTO topics (name, chat_id) VALUES (?, ?)", (name, chat_id)
        )
        self.db.commit()
        return Topic(cur.lastrowid, name, chat_id)

    def topic(self, name: str) -> Topic | None:
        row = self.db.execute(
            "SELECT id, name, chat_id FROM topics WHERE name=?", (name,)
        ).fetchone()
        return Topic(*row) if row else None

    def topic_by_id(self, topic_id: int) -> Topic | None:
        row = self.db.execute(
            "SELECT id, name, chat_id FROM topics WHERE id=?", (topic_id,)
        ).fetchone()
        return Topic(*row) if row else None

    def topics(self) -> list[tuple[Topic, int]]:
        rows = self.db.execute(
            """SELECT t.id, t.name, t.chat_id, COUNT(r.channel_id)
               FROM topics t LEFT JOIN routes r ON r.topic_id = t.id
               GROUP BY t.id ORDER BY t.name"""
        ).fetchall()
        return [(Topic(r[0], r[1], r[2]), r[3]) for r in rows]

    def delete_topic(self, topic: Topic) -> None:
        self.db.execute("DELETE FROM topics WHERE id=?", (topic.id,))
        self.db.commit()

    # routes
    def route(self, channel_id: int) -> Topic | None:
        row = self.db.execute(
            """SELECT t.id, t.name, t.chat_id FROM routes r
               JOIN topics t ON t.id = r.topic_id WHERE r.channel_id=?""",
            (channel_id,),
        ).fetchone()
        return Topic(*row) if row else None

    def set_route(self, channel_id: int, title: str, topic: Topic) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO routes VALUES (?, ?, ?)",
            (channel_id, title, topic.id),
        )
        self.db.execute("DELETE FROM muted WHERE chat_id=?", (channel_id,))
        self.db.commit()

    def remove_route(self, channel_id: int) -> bool:
        cur = self.db.execute("DELETE FROM routes WHERE channel_id=?", (channel_id,))
        self.db.commit()
        return cur.rowcount > 0

    def channels(self, topic: Topic | None = None) -> list[tuple[str, str]]:
        """(title, topic name) pairs, optionally for one topic."""
        sql = """SELECT r.title, t.name FROM routes r JOIN topics t ON t.id = r.topic_id"""
        args: tuple = ()
        if topic:
            sql += " WHERE t.id=?"
            args = (topic.id,)
        return self.db.execute(sql + " ORDER BY t.name, r.title", args).fetchall()

    def channel_rows(self) -> list[tuple[int, str, str]]:
        """(channel_id, title, topic name), sorted by title."""
        return self.db.execute(
            """SELECT r.channel_id, r.title, t.name FROM routes r
               JOIN topics t ON t.id = r.topic_id ORDER BY r.title COLLATE NOCASE"""
        ).fetchall()

    def route_map(self) -> dict[int, int]:
        """channel_id -> topic_id."""
        return dict(self.db.execute("SELECT channel_id, topic_id FROM routes"))

    def hidden_ids(self) -> set[int]:
        return {r[0] for r in self.db.execute("SELECT chat_id FROM hidden")}

    def set_hidden(self, chat_id: int, hidden: bool) -> None:
        if hidden:
            self.db.execute("INSERT OR IGNORE INTO hidden VALUES (?)", (chat_id,))
        else:
            self.db.execute("DELETE FROM hidden WHERE chat_id=?", (chat_id,))
        self.db.commit()

    def muted_ids(self) -> set[int]:
        return {r[0] for r in self.db.execute("SELECT chat_id FROM muted")}

    def set_muted(self, chat_id: int, muted: bool) -> None:
        if muted:
            self.db.execute("INSERT OR IGNORE INTO muted VALUES (?)", (chat_id,))
            self.db.execute("DELETE FROM routes WHERE channel_id=?", (chat_id,))
            self.db.execute("DELETE FROM hidden WHERE chat_id=?", (chat_id,))
        else:
            self.db.execute("DELETE FROM muted WHERE chat_id=?", (chat_id,))
        self.db.commit()

    def routed_ids(self) -> set[int]:
        return {r[0] for r in self.db.execute("SELECT channel_id FROM routes")}
