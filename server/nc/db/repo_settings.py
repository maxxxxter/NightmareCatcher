"""Tabelle settings: Schlüssel/Wert (JSON)."""
from __future__ import annotations

import json
from typing import Any

from nc.db.conn import query_one, tx


def get(key: str, default: Any = None) -> Any:
    row = query_one("SELECT value FROM settings WHERE key = ?", (key,))
    return default if row is None else json.loads(row["value"])


def has(key: str) -> bool:
    return query_one("SELECT 1 FROM settings WHERE key = ?", (key,)) is not None


def set(key: str, value: Any) -> None:  # noqa: A001 - Teil der KV-Schnittstelle
    with tx() as c:
        c.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


class Backend:
    """KVBackend für ncommon.settings_store."""
    get = staticmethod(get)
    set = staticmethod(set)
    has = staticmethod(has)
