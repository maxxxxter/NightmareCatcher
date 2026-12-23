"""Tabellen clients (Endgeräte) und client_samples (WLAN-Werte je Zeitpunkt)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db.conn import query, query_one, tx

_CLIENT_FIELDS = ("name", "ip", "is_wired", "ap_mac", "switch_mac", "switch_port")


def _row(r) -> dict:
    d = dict(r)
    d["is_wired"] = None if d["is_wired"] is None else bool(d["is_wired"])
    d["is_known"] = bool(d["is_known"])
    return d


def upsert(mac: str, seen_ts: Optional[float] = None, **fields) -> bool:
    """Legt einen Client an oder aktualisiert ihn. Gibt True zurück, wenn er neu ist.
    Nur übergebene Felder (aus _CLIENT_FIELDS) werden geändert."""
    ts = seen_ts or time.time()
    data = {k: v for k, v in fields.items() if k in _CLIENT_FIELDS}
    if "is_wired" in data and data["is_wired"] is not None:
        data["is_wired"] = int(bool(data["is_wired"]))
    with tx() as c:
        exists = c.execute("SELECT 1 FROM clients WHERE mac = ?", (mac,)).fetchone()
        if exists:
            sets = ", ".join(f"{k} = ?" for k in data)
            # Nachgelieferte (ältere) Meldungen dürfen last_seen nicht zurücksetzen.
            c.execute(f"UPDATE clients SET {sets + ', ' if sets else ''}"
                      f"last_seen = MAX(IFNULL(last_seen, ?), ?) WHERE mac = ?",
                      (*data.values(), ts, ts, mac))
            return False
        cols = ["mac", "first_seen", "last_seen", *data.keys()]
        c.execute(f"INSERT INTO clients ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                  (mac, ts, ts, *data.values()))
        return True


def set_known(mac: str, known: bool = True) -> None:
    with tx() as c:
        c.execute("UPDATE clients SET is_known = ? WHERE mac = ?", (int(known), mac))


def get(mac: str) -> Optional[dict]:
    r = query_one("SELECT * FROM clients WHERE mac = ?", (mac,))
    return _row(r) if r else None


def find_by_name(name: str) -> Optional[dict]:
    r = query_one("SELECT * FROM clients WHERE name = ? ORDER BY last_seen DESC LIMIT 1", (name,))
    return _row(r) if r else None


def list_all(active_since: Optional[float] = None) -> list[dict]:
    if active_since is None:
        rows = query("SELECT * FROM clients ORDER BY name COLLATE NOCASE")
    else:
        rows = query("SELECT * FROM clients WHERE last_seen >= ? ORDER BY name COLLATE NOCASE", (active_since,))
    return [_row(r) for r in rows]


def insert_sample(mac: str, source: str, ts: Optional[float] = None, rssi: Optional[int] = None,
                  channel: Optional[int] = None, band: Optional[str] = None, bssid: Optional[str] = None,
                  tx_rate_mbps: Optional[float] = None) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO client_samples (ts, mac, rssi, channel, band, bssid, tx_rate_mbps, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts or time.time(), mac, rssi, channel, band, bssid, tx_rate_mbps, source),
        )


def samples(mac: str, since_ts: float, until_ts: Optional[float] = None) -> list[dict]:
    if until_ts is None:
        rows = query("SELECT * FROM client_samples WHERE mac = ? AND ts >= ? ORDER BY ts ASC", (mac, since_ts))
    else:
        rows = query("SELECT * FROM client_samples WHERE mac = ? AND ts >= ? AND ts <= ? ORDER BY ts ASC",
                     (mac, since_ts, until_ts))
    return [dict(r) for r in rows]


def prune(samples_before_ts: float, clients_before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM client_samples WHERE ts < ?", (samples_before_ts,))
        c.execute("DELETE FROM clients WHERE last_seen < ? AND is_known = 0", (clients_before_ts,))
