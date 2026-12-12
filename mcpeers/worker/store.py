import sqlite3
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


class Event(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    source_id: str | None
    type: str
    data: str
    attempts: int


class EventStore:
    def __init__(self, path: str):
        self._path = path
        self._local = threading.local()
        self._conn().executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, timeout=30, isolation_level=None)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    def add(self, type: str, data: str, source_id: str | None = None) -> int | None:
        cur = self._conn().execute(
            "INSERT OR IGNORE INTO events (source_id, type, data) VALUES (?, ?, ?)",
            (source_id, type, data),
        )
        return cur.lastrowid if cur.rowcount else None

    def last_source_id(self) -> str | None:
        row = self._conn().execute(
            "SELECT source_id FROM events WHERE source_id IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else None

    def claim_next(self) -> Event | None:
        conn = self._conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT id, source_id, type, data, attempts FROM events "
                "WHERE status = 'pending' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE events SET status = 'processing', attempts = attempts + 1 WHERE id = ?",
                (row[0],),
            )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return Event(id=row[0], source_id=row[1], type=row[2], data=row[3], attempts=row[4] + 1)

    def mark_done(self, event_id: int) -> None:
        self._conn().execute(
            "UPDATE events SET status = 'done', error = NULL, "
            "processed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (event_id,),
        )

    def mark_failed(self, event_id: int, error: str, retry: bool) -> None:
        self._conn().execute(
            "UPDATE events SET status = ?, error = ? WHERE id = ?",
            ("pending" if retry else "failed", error, event_id),
        )

    def requeue_stuck(self) -> int:
        cur = self._conn().execute("UPDATE events SET status = 'pending' WHERE status = 'processing'")
        return cur.rowcount
