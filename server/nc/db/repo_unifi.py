"""Tabellen unifi_devices (letzter Stand je Gerät) und device_floor_map."""
from __future__ import annotations

import sqlite3
from typing import Optional

from nc.core import state as _state
from nc.db.conn import query, tx


def _num(v) -> Optional[float]:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def device_stats(raw: dict) -> dict:
    """Kennzahlen aus einem Gerät im alten Format (auch normalisierte Integration API).

    - ``channel_util_pct``: höchste Kanalauslastung über ``radio_table_stats[].cu_total``
    - ``ports_up`` / ``ports_total``: aus ``port_table`` (``up``)
    - ``cpu`` / ``mem``: aus ``system-stats``
    Fehlt die Quelle, ist der Wert ``None``.
    """
    cus = [_num(r.get("cu_total")) for r in (raw.get("radio_table_stats") or []) if isinstance(r, dict)]
    cus = [c for c in cus if c is not None and c >= 0]
    ports = [p for p in (raw.get("port_table") or []) if isinstance(p, dict)]
    stats = raw.get("system-stats") if isinstance(raw.get("system-stats"), dict) else {}
    return {
        "channel_util_pct": max(cus) if cus else None,
        "ports_up": sum(1 for p in ports if p.get("up")) if ports else None,
        "ports_total": len(ports) if ports else None,
        "cpu": _num(stats.get("cpu")),
        "mem": _num(stats.get("mem")),
    }


def live_stats() -> dict[str, dict]:
    """Letzte Laufzeitwerte je MAC (klein geschrieben), nur im Speicher: nach einem
    Neustart leer bis zum nächsten UniFi-Abruf (siehe ``state.device_stats``)."""
    return {k: dict(v) for k, v in _state.device_stats.items()}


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
    if mac:
        _state.device_stats[str(mac).lower()] = device_stats(raw or {})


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
