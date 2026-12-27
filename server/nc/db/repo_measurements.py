"""Tabelle measurements: Ping-Messungen der Agenten (inkl. WLAN-Telemetrie ab 2.0)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db.conn import query, tx


def insert(ts: float, device_name: str, floor: str, target_label: str, target_ip: str,
           sent: int, received: int, loss_percent: float, avg_latency_ms: Optional[float],
           jitter_ms: Optional[float], connection_type: Optional[str] = None,
           wlan_signal_percent: Optional[int] = None, wlan_channel: Optional[int] = None,
           rssi_dbm: Optional[int] = None, band: Optional[str] = None, bssid: Optional[str] = None,
           tx_rate_mbps: Optional[float] = None) -> None:
    with tx() as c:
        c.execute(
            """INSERT INTO measurements
               (ts, device_name, floor, target_label, target_ip, sent_count, received_count, loss_percent,
                avg_latency_ms, jitter_ms, connection_type, wlan_signal_percent, wlan_channel,
                rssi_dbm, band, bssid, tx_rate_mbps)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, device_name, floor, target_label, target_ip, sent, received, loss_percent,
             avg_latency_ms, jitter_ms, connection_type, wlan_signal_percent, wlan_channel,
             rssi_dbm, band, bssid, tx_rate_mbps),
        )


def latest_per_device_target(live_only: bool = False) -> list[dict]:
    """Letzte Messung je Gerät und Ziel. ``live_only``: übernommene Historie (P14,
    ``imported``) zählt nicht, auch wenn sie jünger ist als der letzte echte Report."""
    cond = "WHERE imported = 0" if live_only else ""
    rows = query(
        f"""SELECT m.* FROM measurements m
           JOIN (SELECT device_name, target_label, MAX(ts) AS max_ts
                 FROM measurements {cond} GROUP BY device_name, target_label) latest
           ON m.device_name = latest.device_name AND m.target_label = latest.target_label
              AND m.ts = latest.max_ts {"AND m.imported = 0" if live_only else ""}
           ORDER BY m.device_name, m.target_label"""
    )
    return [dict(r) for r in rows]


def device_status(stale_after_seconds: int, loss_warn: float, loss_crit: float,
                  jitter_warn: float, jitter_crit: float, live_only: bool = True) -> list[dict]:
    """Letzter Stand je Agent und Ziel mit Ampel (wie v1.4 /api/status). Aktueller
    Zustand: übernommene Historie (P14) zählt standardmäßig nicht."""
    now = time.time()
    result = []
    for r in latest_per_device_target(live_only=live_only):
        age = now - r["ts"]
        jitter = r["jitter_ms"] or 0
        if age > stale_after_seconds:
            level = "unknown"
        elif r["loss_percent"] >= loss_crit or jitter >= jitter_crit:
            level = "critical"
        elif r["loss_percent"] >= loss_warn or jitter >= jitter_warn:
            level = "warning"
        else:
            level = "ok"
        result.append({
            "device_name": r["device_name"], "floor": r["floor"], "target_label": r["target_label"],
            "target_ip": r["target_ip"], "loss_percent": round(r["loss_percent"], 2),
            "avg_latency_ms": r["avg_latency_ms"], "jitter_ms": r["jitter_ms"],
            "connection_type": r["connection_type"], "wlan_signal_percent": r["wlan_signal_percent"],
            "wlan_channel": r["wlan_channel"], "rssi_dbm": r["rssi_dbm"], "band": r["band"],
            "bssid": r["bssid"], "tx_rate_mbps": r["tx_rate_mbps"],
            "age_seconds": round(age, 1), "level": level,
        })
    return result


def series(device_name: str, target_label: Optional[str], since_ts: float,
           until_ts: Optional[float] = None) -> list[dict]:
    """Rohwerte eines Agenten (optional eines Ziels) im Zeitraum, aufsteigend."""
    sql = "SELECT * FROM measurements WHERE device_name = ? AND ts >= ?"
    params: list = [device_name, since_ts]
    if target_label:
        sql += " AND target_label = ?"
        params.append(target_label)
    if until_ts is not None:
        sql += " AND ts <= ?"
        params.append(until_ts)
    return [dict(r) for r in query(sql + " ORDER BY ts ASC", tuple(params))]


def devices() -> list[str]:
    return [r["device_name"] for r in query("SELECT DISTINCT device_name FROM measurements ORDER BY device_name")]


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM measurements WHERE ts < ?", (before_ts,))
