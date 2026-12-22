"""SQLite store: one file, no other program. Good for a first try, for CI and for one machine."""

from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ..model import CLOSED, IN_PROGRESS, OPEN, Conflict, Item, Note, NotFound, iso, now, parse_time

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL,
  labels TEXT NOT NULL, assignee TEXT NOT NULL DEFAULT '', creator TEXT NOT NULL, meta TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, closed_at TEXT, close_reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS notes (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT NOT NULL REFERENCES items(id), author TEXT NOT NULL, text TEXT NOT NULL,
  at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS notes_by_item ON notes(item, seq);
"""
ALPHABET = "0123456789abcdefghijkmnpqrstuvwxyz"


class SqliteStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _write(self):
        """One transaction that takes the write lock first, so read-then-write inside it is atomic."""
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.executescript(SCHEMA)
        return connection

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        connection = self._connect()
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()

    @staticmethod
    def _item(row: sqlite3.Row) -> Item:
        return Item(
            id=row["id"],
            title=row["title"],
            status=row["status"],
            priority=row["priority"],
            labels=json.loads(row["labels"]),
            assignee=row["assignee"],
            creator=row["creator"],
            description=row["description"],
            meta=json.loads(row["meta"]),
            created_at=parse_time(row["created_at"]),
            updated_at=parse_time(row["updated_at"]),
            started_at=parse_time(row["started_at"]),
            closed_at=parse_time(row["closed_at"]),
            close_reason=row["close_reason"],
            note_count=row["note_count"],
        )

    SELECT = "SELECT items.*, (SELECT count(*) FROM notes WHERE notes.item = items.id) AS note_count FROM items"

    def _get(self, connection: sqlite3.Connection, item_id: str) -> Item:
        row = connection.execute(self.SELECT + " WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise NotFound(f"no item {item_id}")
        return self._item(row)

    # -- store interface --------------------------------------------------------------------------------------------

    def create(self, title, description, priority, labels, meta, actor):
        stamp = iso(now())
        with self._write() as connection:
            while True:
                item_id = "tr-" + "".join(secrets.choice(ALPHABET) for _ in range(5))
                if not connection.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone():
                    break
            connection.execute(
                "INSERT INTO items (id, title, description, status, priority, labels, creator, meta, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    item_id,
                    title,
                    description,
                    OPEN,
                    priority,
                    json.dumps(labels),
                    actor,
                    json.dumps(meta),
                    stamp,
                    stamp,
                ),
            )
        return self.get(item_id)

    def get(self, item_id):
        rows = self._query(self.SELECT + " WHERE id = ?", (item_id,))
        if not rows:
            raise NotFound(f"no item {item_id}")
        return self._item(rows[0])

    def list(self, *, closed=False):
        where = "" if closed else f" WHERE status != '{CLOSED}'"
        return [self._item(row) for row in self._query(self.SELECT + where + " ORDER BY priority, created_at")]

    def claim(self, item_id, actor):
        stamp = iso(now())
        with self._write() as connection:
            item = self._get(connection, item_id)
            if item.assignee == actor and item.status == IN_PROGRESS:
                return item
            if item.assignee or item.status != OPEN:
                raise Conflict(f"{item_id} is held by {item.assignee or 'nobody'} ({item.status})")
            connection.execute(
                "UPDATE items SET status = ?, assignee = ?, started_at = ?, updated_at = ? WHERE id = ?",
                (IN_PROGRESS, actor, stamp, stamp, item_id),
            )
        return self.get(item_id)

    def release(self, item_id, holder):
        with self._write() as connection:
            item = self._get(connection, item_id)
            if item.assignee != holder:
                raise Conflict(f"{item_id} is held by {item.assignee or 'nobody'}, not {holder}")
            connection.execute(
                "UPDATE items SET status = ?, assignee = '', started_at = NULL, updated_at = ? WHERE id = ?",
                (OPEN, iso(now()), item_id),
            )
        return self.get(item_id)

    def set_status(self, item_id, status, actor):
        with self._write() as connection:
            self._get(connection, item_id)
            connection.execute("UPDATE items SET status = ?, updated_at = ? WHERE id = ?", (status, iso(now()), item_id))
        return self.get(item_id)

    def add_note(self, item_id, text, actor):
        with self._write() as connection:
            self._get(connection, item_id)
            connection.execute("INSERT INTO notes (item, author, text, at) VALUES (?,?,?,?)", (item_id, actor, text, iso(now())))

    def notes(self, item_id):
        self.get(item_id)
        rows = self._query("SELECT * FROM notes WHERE item = ? ORDER BY seq", (item_id,))
        return [Note(str(r["seq"]), item_id, r["author"], r["text"], parse_time(r["at"])) for r in rows]

    def close(self, item_id, reason, actor):
        stamp = iso(now())
        with self._write() as connection:
            item = self._get(connection, item_id)
            if item.status == CLOSED:
                raise Conflict(f"{item_id} is already closed")
            if item.assignee and item.assignee != actor:
                raise Conflict(f"{item_id} is held by {item.assignee}, not {actor}")
            connection.execute(
                "UPDATE items SET status = ?, closed_at = ?, close_reason = ?, updated_at = ? WHERE id = ?",
                (CLOSED, stamp, reason, stamp, item_id),
            )
        return self.get(item_id)

    def reopen(self, item_id, reason, actor):
        with self._write() as connection:
            item = self._get(connection, item_id)
            if item.status != CLOSED:
                raise Conflict(f"{item_id} is not closed ({item.status})")
            connection.execute(
                "UPDATE items SET status = ?, assignee = '', closed_at = NULL, close_reason = '', started_at = NULL,"
                " updated_at = ? WHERE id = ?",
                (OPEN, iso(now()), item_id),
            )
        return self.get(item_id)

    def heartbeat(self, item_id, actor):
        return None

    def set_meta(self, item_id, key, value, actor):
        with self._write() as connection:
            item = self._get(connection, item_id)
            item.meta[key] = value
            connection.execute(
                "UPDATE items SET meta = ?, updated_at = ? WHERE id = ?", (json.dumps(item.meta), iso(now()), item_id)
            )

    def prepare(self):
        self._connect().close()
        return f"ledger file {self.path}"

    def health(self):
        rows = self._query("PRAGMA integrity_check")
        ok = rows[0][0] == "ok"
        return ok, f"sqlite {self.path.name}: {'ok' if ok else rows[0][0]}; {len(self.list())} live items"
