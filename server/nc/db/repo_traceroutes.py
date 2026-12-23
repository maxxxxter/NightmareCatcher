"""Tabelle traceroutes: Ergebnisse der Agenten (hops als Liste)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db._util import dumps, loads
from nc.db.conn import query, query_one, tx


def _row(r) -> dict:
    return {"id": r["id"], "ts": r["ts"], "device_name": r["device_name"], "target": r["target"],
            "trigger": r["trigger"], "hops": loads(r["hops_json"], [])}


def insert(device_name: str, target: str, trigger: str, hops: list[dict], ts: Optional[float] = None) -> int:
    with tx() as c:
        cur = c.execute(
            "INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) VALUES (?, ?, ?, ?, ?)",
            (ts or time.time(), device_name, target, trigger, dumps(hops) or "[]"),
        )
        return cur.lastrowid


def get(tr_id: int) -> Optional[dict]:
    r = query_one("SELECT * FROM traceroutes WHERE id = ?", (tr_id,))
    return _row(r) if r else None


def between(since_ts: float, until_ts: Optional[float] = None, device_name: Optional[str] = None) -> list[dict]:
    sql, params = "SELECT * FROM traceroutes WHERE ts >= ?", [since_ts]
    if until_ts is not None:
        sql += " AND ts <= ?"
        params.append(until_ts)
    if device_name:
        sql += " AND device_name = ?"
        params.append(device_name)
    return [_row(r) for r in query(sql + " ORDER BY ts DESC", tuple(params))]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM traceroutes WHERE ts < ?", (before_ts,))
