"""Tabellen incidents und incident_events: Störungsfälle (gruppierte Ereignisse)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db._util import dumps, loads
from nc.db.conn import query, query_one, tx


def _row(r) -> dict:
    return {
        "id": r["id"], "opened_ts": r["opened_ts"], "closed_ts": r["closed_ts"], "status": r["status"],
        "title": r["title"], "cause_rule": r["cause_rule"], "confidence": r["confidence"],
        "scope": loads(r["scope_json"], {}),
    }


def open_incident(title: str, cause_rule: Optional[str] = None, confidence: Optional[float] = None,
                  scope: Optional[dict] = None, opened_ts: Optional[float] = None) -> int:
    with tx() as c:
        cur = c.execute(
            "INSERT INTO incidents (opened_ts, status, title, cause_rule, confidence, scope_json) "
            "VALUES (?, 'open', ?, ?, ?, ?)",
            (opened_ts or time.time(), title, cause_rule, confidence, dumps(scope or {})),
        )
        return cur.lastrowid


def update(incident_id: int, title: Optional[str] = None, cause_rule: Optional[str] = None,
           confidence: Optional[float] = None, scope: Optional[dict] = None) -> None:
    sets, params = [], []
    for col, val in (("title", title), ("cause_rule", cause_rule), ("confidence", confidence)):
        if val is not None:
            sets.append(f"{col} = ?")
            params.append(val)
    if scope is not None:
        sets.append("scope_json = ?")
        params.append(dumps(scope))
    if not sets:
        return
    with tx() as c:
        c.execute(f"UPDATE incidents SET {', '.join(sets)} WHERE id = ?", (*params, incident_id))


def close(incident_id: int, closed_ts: Optional[float] = None) -> None:
    with tx() as c:
        c.execute("UPDATE incidents SET status = 'closed', closed_ts = ? WHERE id = ? AND status = 'open'",
                  (closed_ts or time.time(), incident_id))


def attach_events(incident_id: int, event_ids: list[int]) -> None:
    with tx() as c:
        c.executemany("INSERT OR IGNORE INTO incident_events (incident_id, event_id) VALUES (?, ?)",
                      [(incident_id, eid) for eid in event_ids])


def get(incident_id: int) -> Optional[dict]:
    r = query_one("SELECT * FROM incidents WHERE id = ?", (incident_id,))
    return _row(r) if r else None


def event_ids(incident_id: int) -> list[int]:
    return [r["event_id"] for r in query(
        "SELECT event_id FROM incident_events WHERE incident_id = ? ORDER BY event_id", (incident_id,))]


def incident_for_event(event_id: int) -> Optional[int]:
    r = query_one("SELECT incident_id FROM incident_events WHERE event_id = ?", (event_id,))
    return r["incident_id"] if r else None


def list_open() -> list[dict]:
    return [_row(r) for r in query("SELECT * FROM incidents WHERE status = 'open' ORDER BY opened_ts DESC")]


def list_range(since_ts: float, until_ts: Optional[float] = None, status: Optional[str] = None,
               limit: int = 200) -> list[dict]:
    """Störungen, die im Zeitraum offen waren (auch vorher geöffnete, noch offene)."""
    sql = "SELECT * FROM incidents WHERE (closed_ts IS NULL OR closed_ts >= ?)"
    params: list = [since_ts]
    if until_ts is not None:
        sql += " AND opened_ts <= ?"
        params.append(until_ts)
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY opened_ts DESC LIMIT ?"
    params.append(limit)
    return [_row(r) for r in query(sql, tuple(params))]


def event_counts(incident_ids: list[int]) -> dict[int, int]:
    if not incident_ids:
        return {}
    marks = ",".join("?" * len(incident_ids))
    return {r["incident_id"]: r["n"] for r in query(
        f"SELECT incident_id, COUNT(*) AS n FROM incident_events WHERE incident_id IN ({marks}) "
        f"GROUP BY incident_id", tuple(incident_ids))}


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM incident_events WHERE incident_id IN "
                  "(SELECT id FROM incidents WHERE status = 'closed' AND closed_ts < ?)", (before_ts,))
        c.execute("DELETE FROM incidents WHERE status = 'closed' AND closed_ts < ?", (before_ts,))
