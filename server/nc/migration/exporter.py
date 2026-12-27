"""Lokale Seite des Rollenwechsels: Historie in Stapeln aus der eigenen Datenbank lesen.

Gelesen wird je Tabelle in aufsteigender ``rowid``-Reihenfolge ab einer Startmarke.
Der Server merkt sich die höchste übernommene ``rowid`` je Quell-PC und Tabelle;
der Upload fragt sie vorher ab und macht dort weiter (wiederaufnehmbar, ein
wiederholter Stapel wird nicht doppelt übernommen).
"""
from __future__ import annotations

import json
from typing import Optional

from nc.db.conn import query
from nc.migration.tables import MAX_BATCH_ROWS, TARGET_BATCH_BYTES, TableSpec


def _event_keys(incident_id: int) -> list[list]:
    rows = query(
        """SELECT e.ts, e.source, e.category, e.message, e.device_name
           FROM incident_events ie JOIN events e ON e.id = ie.event_id
           WHERE ie.incident_id = ? ORDER BY e.ts""", (incident_id,))
    return [[r["ts"], r["source"], r["category"], r["message"], r["device_name"]] for r in rows]


def _incident_keys_of_event(event_id: int) -> list[list]:
    rows = query("""SELECT i.opened_ts, i.title FROM incident_events ie JOIN incidents i ON i.id = ie.incident_id
                    WHERE ie.event_id = ?""", (event_id,))
    return [[r["opened_ts"], r["title"]] for r in rows]


def count_between(spec: TableSpec, after_rowid: int, upto_rowid: int) -> int:
    """Zeilen mit after_rowid < rowid <= upto_rowid."""
    if upto_rowid <= after_rowid:
        return 0
    r = query(f"SELECT COUNT(*) AS n FROM {spec.name} WHERE rowid > ? AND rowid <= ?",
              (int(after_rowid), int(upto_rowid)))
    return int(r[0]["n"]) if r else 0


def _event_refs(row: dict) -> None:
    """Verweise eines Ereignisses auf Traceroute oder Störungsfall per Schlüssel statt
    per ID mitgeben: auf dem Server bekommen beide neue IDs (Importer schreibt um)."""
    try:
        detail = json.loads(row.get("detail_json") or "null")
    except ValueError:
        return
    if not isinstance(detail, dict):
        return
    tr = detail.get("traceroute_id")
    if isinstance(tr, int) and not isinstance(tr, bool):
        r = query("SELECT ts, device_name, target FROM traceroutes WHERE id = ?", (tr,))
        if r:
            row["_traceroute_key"] = [r[0]["ts"], r[0]["device_name"], r[0]["target"]]
    inc = detail.get("incident_id")
    if isinstance(inc, int) and not isinstance(inc, bool):
        r = query("SELECT opened_ts, title FROM incidents WHERE id = ?", (inc,))
        if r:
            row["_incident_key"] = [r[0]["opened_ts"], r[0]["title"]]


INCIDENT_EVENT_KEYS = 1000   # höchstens so viele Ereignis-Schlüssel je Störungsfall-Zeile (Stapelgröße)

ROLE_EVENT_MARK = "local_role_change"   # Ereignisse über den Wechsel selbst: nicht hochladen


def rowids_reused(spec: TableSpec, after_rowid: int, last_ts: Optional[float]) -> bool:
    """Hat dieser PC rowids bis ``after_rowid`` neu vergeben (Tabelle war leer und
    füllt sich wieder)? Erkennbar an Zeilen in diesem Bereich, die jünger sind als die
    Zeile, die der Server zuletzt übernommen hat. Im Zweifel True: ein Neustart der
    Tabelle ist dank Schlüsselvergleich auf dem Server harmlos, nur langsamer."""
    if after_rowid <= 0:
        return False
    if max_rowid(spec) < after_rowid:
        return True
    if last_ts is None:
        return False
    r = query(f"SELECT 1 FROM {spec.name} WHERE rowid <= ? AND {spec.order_ts} > ? LIMIT 1",
              (int(after_rowid), float(last_ts)))
    return bool(r)


def max_rowid(spec: TableSpec) -> int:
    r = query(f"SELECT COALESCE(MAX(rowid), 0) AS m FROM {spec.name}")
    return int(r[0]["m"]) if r else 0


def _size(row: dict) -> int:
    return len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8")) + 2


def read_batch(spec: TableSpec, after_rowid: int, limit: int = MAX_BATCH_ROWS,
               max_bytes: int = TARGET_BATCH_BYTES, upto_rowid: Optional[int] = None) -> list[dict]:
    """Nächster Stapel nach ``after_rowid`` (höchstens ``limit`` Zeilen, ungefähr
    ``max_bytes`` JSON). ``upto_rowid``: nur bis zu dieser rowid (Stand beim Start).
    Jede Zeile trägt ``_rowid``; Ereignisse ggf. ``_incidents`` (Schlüssel ihrer Störungsfälle),
    Störungsfälle ``_events`` (Schlüssel der jüngsten
    verknüpften Ereignisse)."""
    cols = ", ".join(spec.columns)
    sql = f"SELECT rowid AS _rowid, {cols} FROM {spec.name} WHERE rowid > ?"
    params: list = [int(after_rowid)]
    if upto_rowid is not None:
        sql += " AND rowid <= ?"
        params.append(int(upto_rowid))
    if spec.name == "events":
        sql += " AND (detail_json IS NULL OR detail_json NOT LIKE ?)"
        params.append(f'%"{ROLE_EVENT_MARK}"%')
    sql += " ORDER BY rowid LIMIT ?"
    params.append(int(limit))
    out: list[dict] = []
    size = 0
    for r in query(sql, tuple(params)):
        row = {k: r[k] for k in r.keys()}
        if spec.name == "incidents":
            # Verknüpfungen kommen vollständig über die Ereignisse (``_incidents``); hier nur
            # die jüngsten als Nachtrag für Ereignisse, die schon früher übernommen wurden.
            keys = _event_keys(row["_rowid"])
            row["_events"] = keys[-INCIDENT_EVENT_KEYS:]
        elif spec.name == "events":
            _event_refs(row)
            inc = _incident_keys_of_event(row["_rowid"])
            if inc:
                row["_incidents"] = inc
        # UTF-8-Bytes zählen (so geht es übers Netz), nicht Zeichen.
        n = _size(row)
        while n > max_bytes and row.get("_events"):
            # Verknüpfungs-Nachtrag ist optional (vollständig über ``_incidents`` der
            # Ereignisse): kürzen, statt den Störungsfall selbst fallen zu lassen.
            row["_events"] = row["_events"][len(row["_events"]) // 2 + 1:] if len(row["_events"]) > 1 else []
            n = _size(row)
        if n > max_bytes:
            # Eine einzelne Zeile über dem Budget (Server-Grenze 512 KB je Anfrage): nur die
            # rowid schicken. Der Server überspringt sie als unvollständig, die Marke rückt
            # trotzdem weiter, statt bei jedem Versuch am selben Stapel zu scheitern.
            row = {"_rowid": row["_rowid"]}
            n = 20
        if out and size + n > max_bytes:
            break
        size += n
        out.append(row)
    return out
