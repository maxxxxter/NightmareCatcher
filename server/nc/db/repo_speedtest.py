"""Tabelle speedtest_history: nur noch lesbar (Speedtest liegt ab 2.0 beim Speed-Monitor)."""
from __future__ import annotations

from nc.db.conn import query, tx


def history(since_ts: float) -> list[dict]:
    return [dict(r) for r in query(
        "SELECT ts, down_mbps, up_mbps, latency_ms FROM speedtest_history WHERE ts >= ? ORDER BY ts ASC",
        (since_ts,))]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM speedtest_history WHERE ts < ?", (before_ts,))
