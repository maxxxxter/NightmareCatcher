"""Server-Seite des Rollenwechsels: Historie eines anderen PCs übernehmen.

Ein Stapel gehört zu genau einer Tabelle und einem Quell-PC (feste Geräte-ID,
``ncommon.measure.device_id``). Zeilen mit ``_rowid`` bis zur schon übernommenen
Marke werden übersprungen, damit ein wiederholter Stapel (Abbruch, Zeitüberschreitung)
nichts doppelt einträgt. Wie eine Tabelle übernommen wird, steht in
``nc.migration.tables``.

Übernommene Ereignisse lösen keine Benachrichtigung und keine Diagnose aus
(direkt in die Tabelle, nicht über ``core.events.emit``). Offene Störungsfälle
des alten PCs kommen geschlossen an: Ihre Diagnose läuft dort nicht mehr.
"""
from __future__ import annotations

import json
import math
import time
from typing import Any, Optional

from nc.db.conn import query, query_one, tx
from nc.migration.tables import BY_NAME, REQUIRED, TableSpec

MAX_FUTURE_SKEW = 300   # Zeitstempel weiter in der Zukunft gelten als ungültig


class ImportError_(ValueError):  # noqa: N801 - eingebautes ImportError nicht überdecken
    pass


def _source(source_id: str) -> Optional[dict]:
    r = query_one("SELECT * FROM history_import_sources WHERE source_id = ?", (source_id,))
    if not r:
        return None
    d = dict(r)
    try:
        d["cutoffs"] = json.loads(d.get("cutoffs_json") or "{}")
    except ValueError:
        d["cutoffs"] = {}
    return d


def status(source_id: str) -> dict:
    """Was der Server von diesem Quell-PC schon hat (für GET .../history)."""
    src = _source(source_id)
    tables = {}
    for r in query("SELECT tbl, last_rowid, last_ts, imported, skipped FROM history_import_progress "
                   "WHERE source_id = ?", (source_id,)):
        tables[r["tbl"]] = {"last_rowid": r["last_rowid"], "last_ts": r["last_ts"], "imported": r["imported"],
                            "skipped": r["skipped"]}
    return {
        "source_id": source_id,
        "source_name": src["source_name"] if src else None,
        "started_ts": src["started_ts"] if src else None,
        "finished_ts": src["finished_ts"] if src else None,
        "tables": tables,
    }


def _valid_ts(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) \
        and 0 < v <= time.time() + MAX_FUTURE_SKEW


def _clean_row(spec: TableSpec, row: dict) -> Optional[dict]:
    """Nur bekannte Spalten, einfache Typen, Pflichtspalten vorhanden; sonst None."""
    out: dict[str, Any] = {}
    for col in spec.columns:
        v = row.get(col)
        if v is not None and not isinstance(v, (str, int, float)):
            if isinstance(v, (dict, list)) and col.endswith("_json"):
                v = json.dumps(v, ensure_ascii=False)
            else:
                return None
        if isinstance(v, float) and not math.isfinite(v):
            v = None
        if isinstance(v, str) and len(v) > 100_000:
            return None
        out[col] = v
    for col in REQUIRED.get(spec.name, ()):
        if out.get(col) is None:
            return None
    ts_col = "opened_ts" if spec.name == "incidents" else ("first_seen" if spec.name == "clients" else "ts")
    if ts_col in out and not _valid_ts(out[ts_col]):
        return None
    return out


def _where_key(spec: TableSpec, row: dict) -> tuple[str, tuple]:
    parts, params = [], []
    for k in spec.key:
        if row.get(k) is None:
            parts.append(f"{k} IS NULL")
        else:
            parts.append(f"{k} = ?")
            params.append(row[k])
    return " AND ".join(parts), tuple(params)


def _insert(c, spec: TableSpec, row: dict, ignore: bool = False) -> int:
    cols = list(row)
    marks = ", ".join("?" * len(cols))
    verb = "INSERT OR IGNORE" if ignore else "INSERT"
    cur = c.execute(f"{verb} INTO {spec.name} ({', '.join(cols)}) VALUES ({marks})", tuple(row[k] for k in cols))
    return cur.rowcount if ignore else 1


def _merge_client(c, row: dict) -> bool:
    cur = c.execute("SELECT * FROM clients WHERE mac = ?", (row["mac"],)).fetchone()
    if cur is None:
        _insert(c, BY_NAME["clients"], row)
        return True
    c.execute(
        """UPDATE clients SET first_seen = MIN(first_seen, ?), last_seen = MAX(last_seen, ?),
                  is_known = MAX(is_known, ?), name = COALESCE(name, ?), ip = COALESCE(ip, ?)
           WHERE mac = ?""",
        (row["first_seen"], row["last_seen"], int(row.get("is_known") or 0), row.get("name"), row.get("ip"),
         row["mac"]))
    return False


def _gapfill_cutoff(c, source_id: str, spec: TableSpec, cutoffs: dict) -> Optional[float]:
    """Grenze für Lückenfüller-Tabellen: erster eigener Wert des Servers beim ersten
    Stapel dieser Tabelle (danach fest, damit eigene neue Werte sie nicht verschieben).
    None = Server hatte noch nichts, alles wird übernommen."""
    if spec.name in cutoffs:
        return cutoffs[spec.name]
    r = c.execute(f"SELECT MIN({spec.ts_column}) AS m FROM {spec.name}").fetchone()
    cutoff = r["m"] if r and r["m"] is not None else None
    cutoffs[spec.name] = cutoff
    c.execute("UPDATE history_import_sources SET cutoffs_json = ? WHERE source_id = ?",
              (json.dumps(cutoffs), source_id))
    return cutoff


def _link_incident(c, incident_id: int, event_keys: Any) -> None:
    if not isinstance(event_keys, list):
        return
    for key in event_keys[:500]:
        if not isinstance(key, list) or len(key) != 5:
            continue
        ts, source, category, message, device = key
        sql = ("SELECT id FROM events WHERE ts = ? AND source = ? AND category = ? AND message = ? AND "
               + ("device_name IS NULL" if device is None else "device_name = ?"))
        params = (ts, source, category, message) + (() if device is None else (device,))
        ev = c.execute(sql + " LIMIT 1", params).fetchone()
        if ev:
            c.execute("INSERT OR IGNORE INTO incident_events (incident_id, event_id) VALUES (?, ?)",
                      (incident_id, ev["id"]))


def import_batch(source_id: str, source_name: str, table: str, rows: list[dict], restart: bool = False) -> dict:
    """Übernimmt einen Stapel. Gibt ``{"imported", "skipped", "last_rowid"}`` zurück.

    ``restart``: Der PC hat rowids dieser Tabelle neu vergeben (Tabelle war leer) und
    beginnt wieder vorn; die Marke wird zurückgesetzt. Bestand (merge) beachtet die
    Marke nie, er ist ohnehin wiederholbar."""
    spec = BY_NAME.get(table)
    if spec is None:
        raise ImportError_(f"Unbekannte Tabelle: {table}")
    now = time.time()
    imported = skipped = 0
    last_ts = None
    with tx() as c:
        src = c.execute("SELECT * FROM history_import_sources WHERE source_id = ?", (source_id,)).fetchone()
        if src is None:
            c.execute("INSERT INTO history_import_sources (source_id, source_name, started_ts, cutoffs_json) "
                      "VALUES (?, ?, ?, '{}')", (source_id, source_name, now))
            cutoffs: dict = {}
        else:
            if source_name and source_name != src["source_name"]:
                c.execute("UPDATE history_import_sources SET source_name = ? WHERE source_id = ?",
                          (source_name, source_id))
            try:
                cutoffs = json.loads(src["cutoffs_json"] or "{}")
            except ValueError:
                cutoffs = {}
        prog = c.execute("SELECT last_rowid FROM history_import_progress WHERE source_id = ? AND tbl = ?",
                         (source_id, table)).fetchone()
        reset = 1 if (restart or spec.mode == "merge") else 0
        last = 0 if (reset or not prog) else int(prog["last_rowid"])
        cutoff = _gapfill_cutoff(c, source_id, spec, cutoffs) if spec.mode == "gapfill" else None
        for raw in rows:
            rid = raw.get("_rowid")
            if not isinstance(rid, int) or isinstance(rid, bool) or rid <= last:
                skipped += 1
                continue
            last = rid
            v = raw.get(spec.order_ts)
            last_ts = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            row = _clean_row(spec, raw)
            if row is None:
                skipped += 1
                continue
            if spec.mode == "merge":
                if spec.name == "clients":
                    ok = _merge_client(c, row)
                else:
                    ok = _insert(c, spec, row, ignore=True) > 0
            elif spec.mode == "dedupe":
                where, params = _where_key(spec, row)
                if c.execute(f"SELECT 1 FROM {spec.name} WHERE {where} LIMIT 1", params).fetchone():
                    ok = False
                else:
                    if spec.name == "events":
                        row["imported"] = 1   # zählt nicht für Diagnose und Mail-Bericht
                    if spec.name == "incidents" and row.get("status") != "closed":
                        row["status"] = "closed"
                        row["closed_ts"] = row.get("closed_ts") or now
                    cur = c.execute(
                        f"INSERT INTO {spec.name} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
                    if spec.name == "incidents":
                        _link_incident(c, cur.lastrowid, raw.get("_events"))
                    ok = True
            else:  # gapfill
                ok = cutoff is None or row[spec.ts_column] < cutoff
                if ok:
                    where, params = _where_key(spec, row)
                    ok = c.execute(f"SELECT 1 FROM {spec.name} WHERE {where} LIMIT 1", params).fetchone() is None
                if ok:
                    _insert(c, spec, row)
            if ok:
                imported += 1
            else:
                skipped += 1
        c.execute(
            """INSERT INTO history_import_progress (source_id, tbl, last_rowid, last_ts, imported, skipped)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_id, tbl) DO UPDATE SET
                   last_ts = CASE WHEN ? OR excluded.last_rowid > last_rowid THEN excluded.last_ts ELSE last_ts END,
                   last_rowid = CASE WHEN ? THEN excluded.last_rowid ELSE MAX(last_rowid, excluded.last_rowid) END,
                   imported = imported + excluded.imported, skipped = skipped + excluded.skipped""",
            (source_id, table, last, last_ts, imported, skipped, reset, reset))
    return {"imported": imported, "skipped": skipped, "last_rowid": last}


def finish(source_id: str, source_name: str) -> dict:
    """Abschluss: Zeitpunkt merken und einmal im Ereignisprotokoll vermerken."""
    st = status(source_id)
    if st["started_ts"] is None:
        with tx() as c:
            c.execute("INSERT OR IGNORE INTO history_import_sources (source_id, source_name, started_ts, cutoffs_json) "
                      "VALUES (?, ?, ?, '{}')", (source_id, source_name, time.time()))
    first = st["finished_ts"] is None
    now = time.time()
    with tx() as c:
        # Lückenfüller ohne Grenze (Server hatte beim ersten Stapel noch nichts): ab jetzt
        # ist der Server für diese Zeitreihen zuständig. Spätere Uploads desselben PCs
        # (z. B. nach einer Zeit mit eigener Auswertung) füllen nur noch die Zeit davor.
        src = c.execute("SELECT cutoffs_json FROM history_import_sources WHERE source_id = ?",
                        (source_id,)).fetchone()
        try:
            cutoffs = json.loads(src["cutoffs_json"] or "{}") if src else {}
        except ValueError:
            cutoffs = {}
        for spec in BY_NAME.values():
            if spec.mode == "gapfill" and cutoffs.get(spec.name) is None:
                cutoffs[spec.name] = now
        c.execute("UPDATE history_import_sources SET finished_ts = ?, cutoffs_json = ? WHERE source_id = ?",
                  (now, json.dumps(cutoffs), source_id))
    if first:
        total = sum(t["imported"] for t in st["tables"].values())
        from nc.core.events import emit
        emit("server", "info", "system",
             f"Historie von '{source_name or source_id}' übernommen: {total} Einträge.",
             device_name=source_name or None, detail={"source_id": source_id, "tables": st["tables"]})
    return status(source_id)
