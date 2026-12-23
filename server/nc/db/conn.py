"""Eine gemeinsame SQLite-Verbindung (WAL) mit Schreib-Lock."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator, Optional

lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None
_path: Optional[str] = None


def init(db_path: str) -> None:
    """Öffnet die Datenbank und bringt das Schema auf den neuesten Stand."""
    global _conn, _path
    close()
    _conn = sqlite3.connect(db_path, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _path = db_path
    with lock:
        # WAL: Lesen (Dashboard) und Schreiben (Loops) blockieren sich nicht.
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.execute("PRAGMA foreign_keys=ON")
    from nc.db import schema
    schema.migrate(_conn, backup_path=db_path if db_path != ":memory:" else None)


def close() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except sqlite3.Error:
            pass
    _conn = None


def connection() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("Datenbank nicht initialisiert (nc.db.init aufrufen)")
    return _conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """Schreib-Transaktion unter dem Lock; Commit am Ende, Rollback bei Fehler."""
    conn = connection()
    with lock:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = connection()
    with lock:
        return conn.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
    conn = connection()
    with lock:
        return conn.execute(sql, params).fetchone()
