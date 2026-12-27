"""Tabelle events. Schreiben bitte nur über nc.core.events.emit()."""
from __future__ import annotations

from typing import Optional

from nc.db._util import dumps, loads
from nc.db.conn import query, query_one, tx


def _row(r, with_detail: bool = True) -> dict:
    d = {
        "id": r["id"], "ts": r["ts"], "source": r["source"], "severity": r["severity"],
        "category": r["category"], "device_name": r["device_name"], "floor": r["floor"],
        "message": r["message"],
        # P14: von einem anderen PC übernommen (Historie), nicht live entstanden
        "imported": bool(r["imported"]) if "imported" in r.keys() else False,
    }
    if with_detail:
        d["detail"] = loads(r["detail_json"])
    return d


def insert(ts: float, source: str, severity: str, category: str, device_name: Optional[str],
           floor: Optional[str], message: str, detail: Optional[dict]) -> int:
    with tx() as c:
        cur = c.execute(
            """INSERT INTO events (ts, source, severity, category, device_name, floor, message, detail_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, source, severity, category, device_name, floor, message, dumps(detail)),
        )
        return cur.lastrowid


def get(event_id: int) -> Optional[dict]:
    r = query_one("SELECT * FROM events WHERE id = ?", (event_id,))
    return _row(r) if r else None


def get_many(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return [_row(r) for r in query(f"SELECT * FROM events WHERE id IN ({marks}) ORDER BY ts ASC", tuple(ids))]


def recent(limit: int = 100) -> list[dict]:
    return [_row(r) for r in query("SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,))]


def with_correlation(limit: int, window_seconds: int) -> list[dict]:
    """Neueste Ereignisse, je mit zeitgleichen Ereignissen anderer Quellen (v1.4)."""
    rows = query("SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,))
    pool = query("SELECT id, ts, source, floor, message FROM events ORDER BY ts DESC LIMIT ?", (limit * 4,))
    result = []
    for r in rows:
        related = [
            {"id": o["id"], "source": o["source"], "message": o["message"]}
            for o in pool
            if o["id"] != r["id"] and abs(o["ts"] - r["ts"]) <= window_seconds
            and o["source"] != r["source"]
            and (o["floor"] == r["floor"] or o["floor"] is None or r["floor"] is None)
        ]
        result.append({**_row(r), "related": related})
    return result


def since(ts: float, until_ts: Optional[float] = None, live_only: bool = False) -> list[dict]:
    """Ereignisse ab ``ts``. ``live_only``: ohne übernommene Historie (P14, ``imported``),
    für alles, was den aktuellen Zustand zeigt (Diagnose, MQTT, Ampel, Heimnetz-Zustand)."""
    live = " AND imported = 0" if live_only else ""
    if until_ts is None:
        rows = query(f"SELECT * FROM events WHERE ts >= ?{live} ORDER BY ts ASC", (ts,))
    else:
        rows = query(f"SELECT * FROM events WHERE ts >= ? AND ts <= ?{live} ORDER BY ts ASC", (ts, until_ts))
    return [_row(r, with_detail=False) for r in rows]


def after_id(last_id: int, live_only: bool = False) -> list[dict]:
    """Nach last_id gespeicherte Ereignisse - auch nachgelieferte mit altem Zeitstempel."""
    live = " AND imported = 0" if live_only else ""
    return [_row(r, with_detail=False)
            for r in query(f"SELECT * FROM events WHERE id > ?{live} ORDER BY ts ASC", (last_id,))]


def max_id() -> int:
    row = query_one("SELECT MAX(id) FROM events")
    return row[0] or 0


def search(since_ts: float, until_ts: Optional[float] = None, severity: Optional[list[str]] = None,
           category: Optional[list[str]] = None, device_name: Optional[str] = None,
           floor: Optional[str] = None, limit: int = 500, live_only: bool = False) -> list[dict]:
    """Gefilterte Ereignisliste, neueste zuerst. ``live_only``: ohne übernommene Historie
    (P14, ``imported``), schon vor dem ``LIMIT``."""
    sql = "SELECT * FROM events WHERE ts >= ?"
    params: list = [since_ts]
    if live_only:
        sql += " AND imported = 0"
    if until_ts is not None:
        sql += " AND ts <= ?"
        params.append(until_ts)
    for col, values in (("severity", severity), ("category", category)):
        if values:
            sql += f" AND {col} IN ({','.join('?' * len(values))})"
            params.extend(values)
    if device_name:
        sql += " AND device_name = ?"
        params.append(device_name)
    if floor:
        sql += " AND floor = ?"
        params.append(floor)
    sql += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    return [_row(r) for r in query(sql, tuple(params))]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM events WHERE ts < ?", (before_ts,))
