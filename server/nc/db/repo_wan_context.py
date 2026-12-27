"""Tabelle wan_context: Internet-Kontext (Gateway-Grundabfrage, Speed-Monitor, Webhook)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db.conn import query, query_one, tx


def insert(source: str, ts: Optional[float] = None, up: Optional[bool] = None,
           latency_ms: Optional[float] = None, down_bps: Optional[float] = None,
           up_bps: Optional[float] = None, loss_percent: Optional[float] = None,
           jitter_ms: Optional[float] = None) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO wan_context (ts, source, up, latency_ms, down_bps, up_bps, loss_percent, jitter_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts or time.time(), source, None if up is None else int(bool(up)), latency_ms, down_bps, up_bps,
             loss_percent, jitter_ms),
        )


def _row(r) -> dict:
    d = dict(r)
    d["up"] = None if d["up"] is None else bool(d["up"])
    return d


def latest(source: Optional[str] = None, live_only: bool = False) -> Optional[dict]:
    """Letzter Eintrag. ``live_only``: übernommene Historie (P14, ``imported``) überspringen."""
    live = " AND imported = 0" if live_only else ""
    if source:
        r = query_one(f"SELECT * FROM wan_context WHERE source = ?{live} ORDER BY ts DESC LIMIT 1", (source,))
    else:
        r = query_one(f"SELECT * FROM wan_context WHERE 1 = 1{live} ORDER BY ts DESC LIMIT 1")
    return _row(r) if r else None


def between(since_ts: float, until_ts: Optional[float] = None, source: Optional[str] = None) -> list[dict]:
    sql, params = "SELECT * FROM wan_context WHERE ts >= ?", [since_ts]
    if until_ts is not None:
        sql += " AND ts <= ?"
        params.append(until_ts)
    if source:
        sql += " AND source = ?"
        params.append(source)
    return [_row(r) for r in query(sql + " ORDER BY ts ASC", tuple(params))]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM wan_context WHERE ts < ?", (before_ts,))
