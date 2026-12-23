"""Tabelle topology_links: wer hängt an wem (Gateway -> Switch -> AP -> Client)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db.conn import query, tx


def upsert(child_mac: str, parent_mac: Optional[str], port: Optional[int] = None,
           ts: Optional[float] = None) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO topology_links (child_mac, parent_mac, port, ts) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(child_mac) DO UPDATE SET parent_mac = excluded.parent_mac, port = excluded.port, "
            "ts = excluded.ts",
            (child_mac, parent_mac, port, ts or time.time()),
        )


def all_links() -> list[dict]:
    return [dict(r) for r in query("SELECT * FROM topology_links")]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM topology_links WHERE ts < ?", (before_ts,))
