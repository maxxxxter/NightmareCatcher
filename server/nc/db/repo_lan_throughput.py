"""Tabellen lan_throughput (Rohwerte, 3 Tage) und lan_throughput_5m (5-min-Verdichtung, 30 Tage).

Interner Durchsatz in Bit/s je Gerät; port_idx None = Uplink des Geräts.
Auslastung = max(rx, tx) / (link_mbps * 1e6) - ohne link_mbps keine Prozentangabe.
"""
from __future__ import annotations

import time
from typing import Optional

from nc.db import repo_settings
from nc.db.conn import connection, lock, query, tx

BUCKET = 300
_MARK_KEY = "_lan_throughput_5m_until"


def insert(samples: list[dict], ts: Optional[float] = None) -> None:
    """samples: [{"device_mac", "port_idx" (None=Uplink), "rx_bps", "tx_bps", "link_mbps"}]"""
    now = ts or time.time()
    with tx() as c:
        c.executemany(
            "INSERT INTO lan_throughput (ts, device_mac, port_idx, rx_bps, tx_bps, link_mbps) VALUES (?, ?, ?, ?, ?, ?)",
            [(s.get("ts", now), s["device_mac"], s.get("port_idx"), s.get("rx_bps"), s.get("tx_bps"),
              s.get("link_mbps")) for s in samples],
        )


def utilization_pct(rx_bps: Optional[float], tx_bps: Optional[float], link_mbps: Optional[float]) -> Optional[float]:
    if not link_mbps or link_mbps <= 0 or (rx_bps is None and tx_bps is None):
        return None
    return round(max(rx_bps or 0, tx_bps or 0) / (link_mbps * 1e6) * 100, 1)


def latest(device_mac: Optional[str] = None, uplinks_only: bool = False, live_only: bool = False) -> list[dict]:
    """Letzter Wert je (Gerät, Port).

    Index-freundlich ("loose index scan" über idx_lan_throughput): Geräte und
    Ports werden per MIN(...) > vorheriger Wert ermittelt, der letzte Wert je
    Paar per MAX(ts) mit Gleichheit auf (device_mac, port_idx). Das sind einige
    hundert Index-Suchen statt eines vollen Scans (vorher ~0,35 s bei 1 Mio.
    Zeilen wegen IFNULL im JOIN). Bei gleichem Zeitstempel kommen wie bisher
    alle Zeilen mit diesem Zeitstempel zurück."""
    conn = connection()
    out: list[dict] = []
    with lock:
        if device_mac:
            macs = [device_mac]
        else:
            macs = []
            row = conn.execute("SELECT MIN(device_mac) FROM lan_throughput").fetchone()
            while row is not None and row[0] is not None:
                macs.append(row[0])
                row = conn.execute("SELECT MIN(device_mac) FROM lan_throughput WHERE device_mac > ?",
                                   (row[0],)).fetchone()
        for mac in macs:
            ports: list[Optional[int]] = []
            if conn.execute("SELECT 1 FROM lan_throughput WHERE device_mac = ? AND port_idx IS NULL LIMIT 1",
                            (mac,)).fetchone():
                ports.append(None)
            if not uplinks_only:
                row = conn.execute("SELECT MIN(port_idx) FROM lan_throughput "
                                   "WHERE device_mac = ? AND port_idx IS NOT NULL", (mac,)).fetchone()
                while row is not None and row[0] is not None:
                    ports.append(row[0])
                    row = conn.execute("SELECT MIN(port_idx) FROM lan_throughput "
                                       "WHERE device_mac = ? AND port_idx > ?", (mac, row[0])).fetchone()
            live = " AND imported = 0" if live_only else ""   # P14: übernommene Historie überspringen
            for port in ports:
                out.extend(dict(r) for r in conn.execute(
                    f"""SELECT * FROM lan_throughput WHERE device_mac = ? AND port_idx IS ?{live} AND ts =
                           (SELECT MAX(ts) FROM lan_throughput WHERE device_mac = ? AND port_idx IS ?{live})""",
                    (mac, port, mac, port)))
    return out


def query_range(device_mac: str, port_idx: Optional[int], since_ts: float, until_ts: Optional[float] = None,
                max_points: int = 120) -> list[dict]:
    """Verlauf eines Uplinks/Ports, höchstens max_points Punkte {"ts", "rx_bps", "tx_bps"}.
    Nutzt Rohwerte, wo vorhanden, sonst die 5-min-Verdichtung (ältere Zeiträume)."""
    until_ts = until_ts or time.time()
    port_sql = "port_idx IS NULL" if port_idx is None else "port_idx = ?"
    pp: tuple = () if port_idx is None else (port_idx,)
    raw = query(f"SELECT ts, rx_bps, tx_bps FROM lan_throughput WHERE device_mac = ? AND {port_sql} "
                f"AND ts >= ? AND ts <= ? ORDER BY ts", (device_mac, *pp, since_ts, until_ts))
    rows = [dict(r) for r in raw]
    first_raw = rows[0]["ts"] if rows else until_ts
    if first_raw - since_ts > BUCKET:
        old = query(f"SELECT ts, rx_avg_bps AS rx_bps, tx_avg_bps AS tx_bps FROM lan_throughput_5m "
                    f"WHERE device_mac = ? AND {port_sql} AND ts >= ? AND ts < ? ORDER BY ts",
                    (device_mac, *pp, since_ts, first_raw))
        rows = [dict(r) for r in old] + rows
    return _downsample(rows, since_ts, until_ts, max_points)


def _downsample(rows: list[dict], since_ts: float, until_ts: float, max_points: int) -> list[dict]:
    if len(rows) <= max_points:
        return rows
    step = max((until_ts - since_ts) / max_points, 1)
    buckets: dict[int, list[dict]] = {}
    for r in rows:
        buckets.setdefault(min(int((r["ts"] - since_ts) / step), max_points - 1), []).append(r)
    out = []
    for idx in sorted(buckets):
        b = buckets[idx]
        rx = [x["rx_bps"] for x in b if x["rx_bps"] is not None]
        txv = [x["tx_bps"] for x in b if x["tx_bps"] is not None]
        out.append({"ts": round(since_ts + idx * step), "rx_bps": sum(rx) / len(rx) if rx else None,
                    "tx_bps": sum(txv) / len(txv) if txv else None})
    return out


def compact(now: Optional[float] = None) -> int:
    """Verdichtet alle abgeschlossenen 5-min-Buckets seit dem letzten Lauf. Gibt die Anzahl neuer Zeilen zurück."""
    now = now or time.time()
    until = (int(now) // BUCKET) * BUCKET           # nur abgeschlossene Buckets
    start = repo_settings.get(_MARK_KEY)
    if start is None:
        row = query("SELECT MIN(ts) AS m FROM lan_throughput")[0]
        if row["m"] is None:
            return 0
        start = (int(row["m"]) // BUCKET) * BUCKET
    if until <= start:
        return 0
    with tx() as c:
        cur = c.execute(
            f"""INSERT INTO lan_throughput_5m
                (ts, device_mac, port_idx, rx_avg_bps, tx_avg_bps, rx_max_bps, tx_max_bps, link_mbps)
                SELECT b, device_mac, port_idx, rx_avg, tx_avg, rx_max, tx_max, link FROM (
                    SELECT CAST(ts / {BUCKET} AS INTEGER) * {BUCKET} AS b, device_mac, port_idx,
                           AVG(rx_bps) AS rx_avg, AVG(tx_bps) AS tx_avg, MAX(rx_bps) AS rx_max,
                           MAX(tx_bps) AS tx_max, MAX(link_mbps) AS link
                    FROM lan_throughput WHERE ts >= ? AND ts < ?
                    GROUP BY b, device_mac, port_idx) agg
                -- schon vorhandene Buckets (z. B. beim Rollenwechsel mit der Historie eines
                -- anderen PCs übernommen) nicht doppelt anlegen
                WHERE NOT EXISTS (SELECT 1 FROM lan_throughput_5m f WHERE f.device_mac = agg.device_mac
                                  AND f.port_idx IS agg.port_idx AND f.ts = agg.b)""", (start, until))
        added = cur.rowcount
    repo_settings.set(_MARK_KEY, until)
    return added


def prune(raw_before_ts: float, compact_before_ts: float, now: Optional[float] = None) -> None:
    compact(now)
    with tx() as c:
        c.execute("DELETE FROM lan_throughput WHERE ts < ?", (raw_before_ts,))
        c.execute("DELETE FROM lan_throughput_5m WHERE ts < ?", (compact_before_ts,))
