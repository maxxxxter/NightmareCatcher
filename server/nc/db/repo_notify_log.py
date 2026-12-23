"""Tabelle notify_log: versendete/fehlgeschlagene/unterdrückte Benachrichtigungen."""
from __future__ import annotations

import time
from typing import Optional

from nc.db.conn import query, tx


def insert(channel: str, status: str, incident_id: Optional[int] = None, detail: Optional[str] = None,
           ts: Optional[float] = None) -> int:
    with tx() as c:
        cur = c.execute("INSERT INTO notify_log (ts, channel, incident_id, status, detail) VALUES (?, ?, ?, ?, ?)",
                        (ts or time.time(), channel, incident_id, status, detail))
        return cur.lastrowid


def recent(limit: int = 100, channel: Optional[str] = None) -> list[dict]:
    if channel:
        rows = query("SELECT * FROM notify_log WHERE channel = ? ORDER BY ts DESC LIMIT ?", (channel, limit))
    else:
        rows = query("SELECT * FROM notify_log ORDER BY ts DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def last_sent(channel: str, incident_id: Optional[int] = None) -> Optional[float]:
    if incident_id is None:
        rows = query("SELECT MAX(ts) AS m FROM notify_log WHERE channel = ? AND status = 'sent'", (channel,))
    else:
        rows = query("SELECT MAX(ts) AS m FROM notify_log WHERE channel = ? AND status = 'sent' "
                     "AND incident_id = ?", (channel, incident_id))
    return rows[0]["m"] if rows else None


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM notify_log WHERE ts < ?", (before_ts,))
