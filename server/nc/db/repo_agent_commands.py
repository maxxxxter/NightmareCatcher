"""Tabelle agent_commands: Aufträge an Agenten (Agent holt sie ab)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db._util import dumps, loads
from nc.db.conn import query, query_one, tx

# Nicht abgeholte Aufträge verfallen nach dieser Zeit (Agent war offline).
EXPIRE_SECONDS = 600


def _row(r) -> dict:
    return {"id": r["id"], "device_name": r["device_name"], "created_ts": r["created_ts"], "kind": r["kind"],
            "payload": loads(r["payload_json"], {}), "picked_ts": r["picked_ts"], "done_ts": r["done_ts"],
            "result": loads(r["result_json"])}


def create(device_name: str, kind: str, payload: Optional[dict] = None) -> int:
    with tx() as c:
        cur = c.execute(
            "INSERT INTO agent_commands (device_name, created_ts, kind, payload_json) VALUES (?, ?, ?, ?)",
            (device_name, time.time(), kind, dumps(payload or {})),
        )
        return cur.lastrowid


def count_open(device_name: str) -> int:
    """Nicht erledigte, nicht verfallene Aufträge eines Geräts (abgeholt oder nicht)."""
    r = query_one("SELECT COUNT(*) AS n FROM agent_commands WHERE device_name = ? AND done_ts IS NULL "
                  "AND created_ts >= ?", (device_name, time.time() - EXPIRE_SECONDS))
    return int(r["n"]) if r else 0


def find_open(device_name: str, kind: str, target: Optional[str] = None) -> Optional[int]:
    """Jüngster noch offener Auftrag (nicht erledigt, nicht verfallen) dieser Art für das Gerät,
    bei ``target`` nur mit demselben Ziel im Payload. Für das Wiederverwenden statt Doppeln."""
    rows = query("SELECT * FROM agent_commands WHERE device_name = ? AND kind = ? AND done_ts IS NULL "
                 "AND created_ts >= ? ORDER BY id DESC", (device_name, kind, time.time() - EXPIRE_SECONDS))
    for r in rows:
        if target is None or loads(r["payload_json"], {}).get("target") == target:
            return r["id"]
    return None


def pick_pending(device_name: str) -> list[dict]:
    """Offene, nicht verfallene Aufträge abholen und als abgeholt markieren."""
    now = time.time()
    with tx() as c:
        rows = c.execute(
            "SELECT * FROM agent_commands WHERE device_name = ? AND picked_ts IS NULL AND created_ts >= ? "
            "ORDER BY id", (device_name, now - EXPIRE_SECONDS)).fetchall()
        if rows:
            c.executemany("UPDATE agent_commands SET picked_ts = ? WHERE id = ?", [(now, r["id"]) for r in rows])
    return [{**_row(r), "picked_ts": now} for r in rows]


def complete(cmd_id: int, device_name: str, result: Optional[dict]) -> bool:
    with tx() as c:
        cur = c.execute("UPDATE agent_commands SET done_ts = ?, result_json = ? "
                        "WHERE id = ? AND device_name = ? AND done_ts IS NULL",
                        (time.time(), dumps(result), cmd_id, device_name))
        return cur.rowcount > 0


def get(cmd_id: int) -> Optional[dict]:
    r = query_one("SELECT * FROM agent_commands WHERE id = ?", (cmd_id,))
    return _row(r) if r else None


def recent(device_name: Optional[str] = None, limit: int = 50) -> list[dict]:
    if device_name:
        rows = query("SELECT * FROM agent_commands WHERE device_name = ? ORDER BY id DESC LIMIT ?",
                     (device_name, limit))
    else:
        rows = query("SELECT * FROM agent_commands ORDER BY id DESC LIMIT ?", (limit,))
    return [_row(r) for r in rows]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM agent_commands WHERE created_ts < ?", (before_ts,))
