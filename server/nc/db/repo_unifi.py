"""Tabellen unifi_devices (letzter Stand je Gerät) und device_floor_map."""
from __future__ import annotations

import sqlite3
from typing import Optional

from nc.db.conn import query, tx


def _upsert_device_sql(conn: sqlite3.Connection, ts, mac, name, dtype, state, raw: dict) -> None:
    conn.execute(
        """INSERT INTO unifi_devices
           (device_mac, ts, device_name, device_type, state, model, uptime, satisfaction, num_sta, ip)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(device_mac) DO UPDATE SET
             ts = excluded.ts, device_name = excluded.device_name, device_type = excluded.device_type,
             state = excluded.state, model = excluded.model, uptime = excluded.uptime,
             satisfaction = excluded.satisfaction, num_sta = excluded.num_sta, ip = excluded.ip""",
        (mac, ts, name, dtype, state, raw.get("model"), raw.get("uptime"), raw.get("satisfaction"),
         raw.get("num_sta"), raw.get("ip") or raw.get("connect_request_ip")),
    )


def upsert_device(ts: float, mac: str, name: Optional[str], dtype: Optional[str],
                  state: Optional[int], raw: dict) -> None:
    with tx() as c:
        _upsert_device_sql(c, ts, mac, name, dtype, state, raw)


def latest_devices() -> list[dict]:
    rows = query("SELECT * FROM unifi_devices")
    floor_map = {r["device_mac"]: (r["floor"], r["source"])
                 for r in query("SELECT device_mac, floor, source FROM device_floor_map")}
    result = []
    for r in rows:
        floor, floor_source = floor_map.get(r["device_mac"], (None, None))
        result.append({
            "device_mac": r["device_mac"], "device_name": r["device_name"], "device_type": r["device_type"],
            "state": r["state"], "ts": r["ts"], "model": r["model"], "uptime": r["uptime"],
            "satisfaction": r["satisfaction"], "num_sta": r["num_sta"],
            "floor": floor or None, "floor_source": floor_source, "ip": r["ip"],
        })
    return result


def latest_names() -> dict[str, str]:
    return {r["device_mac"]: r["device_name"]
            for r in query("SELECT device_mac, device_name FROM unifi_devices") if r["device_name"]}


def set_floor(mac: str, floor: Optional[str], source: str = "manual") -> None:
    """floor '' = bewusst nicht zugeordnet; source 'auto' | 'manual'."""
    with tx() as c:
        c.execute(
            "INSERT INTO device_floor_map (device_mac, floor, source) VALUES (?, ?, ?) "
            "ON CONFLICT(device_mac) DO UPDATE SET floor = excluded.floor, source = excluded.source",
            (mac, floor or "", source),
        )


def floor_map() -> dict[str, str]:
    return {r["device_mac"]: r["floor"]
            for r in query("SELECT device_mac, floor FROM device_floor_map") if r["floor"]}


def floor_entries() -> dict[str, dict]:
    return {r["device_mac"]: {"floor": r["floor"], "source": r["source"]}
            for r in query("SELECT device_mac, floor, source FROM device_floor_map")}


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM unifi_devices WHERE ts < ?", (before_ts,))
