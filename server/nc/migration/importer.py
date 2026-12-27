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

MAX_FUTURE_SKEW = 300
# Tabellen mit Spalte ``imported``: übernommene Zeilen zählen nicht als aktueller Zustand
# (Diagnose, Mail-Bericht), auch wenn sie nur Minuten alt sind.
LIVE_EXCLUDED = frozenset({"events", "measurements", "lan_throughput", "wan_context"})   # Zeitstempel weiter in der Zukunft gelten als ungültig


class ImportError_(ValueError):  # noqa: N801 - eingebautes ImportError nicht überdecken
    pass


def _source(source_id: str) -> Optional[dict]:
    r = query_one("SELECT * FROM history_import_sources WHERE source_id = ?", (source_id,))
    return dict(r) if r else None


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


def _in_scope(spec: TableSpec, row: dict) -> bool:
    """Gilt für diese Zeile die Lückenfüller-Regel (sonst nur Schlüssel-Abgleich)?"""
    if spec.gapfill_scope is None:
        return True
    col, val = spec.gapfill_scope
    return row.get(col) == val


def _scope_sql(spec: TableSpec) -> tuple[str, tuple]:
    if spec.gapfill_scope is None:
        return "", ()
    return f" WHERE {spec.gapfill_scope[0]} = ?", (spec.gapfill_scope[1],)


def _own_from(c, spec: TableSpec) -> Optional[float]:
    """Grenze für Lückenfüller-Tabellen, für alle Quell-PCs gleich: erster eigener Wert
    des Servers. Ermittelt beim allerersten Import in diese Tabelle, also bevor dort
    übernommene Zeilen liegen, und danach fest (eigene neue Werte und spätere Importe
    verschieben sie nicht). None = Server hatte noch nichts (bis zum ersten Abschluss,
    siehe :func:`finish`)."""
    r = c.execute("SELECT own_from FROM history_gapfill_bounds WHERE tbl = ?", (spec.name,)).fetchone()
    if r is not None:
        return r["own_from"]
    where, params = _scope_sql(spec)
    m = c.execute(f"SELECT MIN({spec.ts_column}) AS m FROM {spec.name}{where}", params).fetchone()
    own_from = m["m"] if m and m["m"] is not None else None
    c.execute("INSERT INTO history_gapfill_bounds (tbl, own_from) VALUES (?, ?)", (spec.name, own_from))
    return own_from


def _foreign_ranges(c, source_id: str, spec: TableSpec) -> list[tuple[float, float]]:
    """Zeiträume, die andere Quell-PCs in dieser Tabelle schon gefüllt haben."""
    return [(r["gap_min_ts"], r["gap_max_ts"]) for r in c.execute(
        "SELECT gap_min_ts, gap_max_ts FROM history_import_progress "
        "WHERE tbl = ? AND source_id != ? AND gap_min_ts IS NOT NULL AND gap_max_ts IS NOT NULL",
        (spec.name, source_id))]


def _mapped(c, source_id: str, tbl: str, src_id: Any) -> Optional[int]:
    """Server-ID zu einer Quell-ID (nur, wenn der Eintrag noch existiert)."""
    if not isinstance(src_id, int) or isinstance(src_id, bool):
        return None
    r = c.execute(f"""SELECT m.dst_id FROM history_import_ids m JOIN {tbl} t ON t.id = m.dst_id
                      WHERE m.source_id = ? AND m.tbl = ? AND m.src_id = ?""", (source_id, tbl, src_id)).fetchone()
    return r["dst_id"] if r else None


def _remember(c, source_id: str, tbl: str, src_id: int, dst_id: int) -> None:
    c.execute("INSERT OR REPLACE INTO history_import_ids (source_id, tbl, src_id, dst_id) VALUES (?, ?, ?, ?)",
              (source_id, tbl, src_id, dst_id))


def _remap_event_refs(c, source_id: str, row: dict, raw: dict) -> None:
    """IDs in ``detail_json`` eines übernommenen Ereignisses auf die IDs des Servers
    umschreiben: Traceroute über ``_traceroute_key``, Störungsfall über die feste
    Zuordnung (Störungsfälle kommen vor den Ereignissen). Unauflösbare Verweise fallen
    weg, statt auf einen fremden Eintrag zu zeigen."""
    try:
        detail = json.loads(row.get("detail_json") or "null")
    except ValueError:
        return
    if not isinstance(detail, dict) or not ({"traceroute_id", "incident_id"} & detail.keys()):
        return
    if "traceroute_id" in detail:
        key, new = raw.get("_traceroute_key"), None
        if isinstance(key, list) and len(key) == 3:
            r = c.execute("SELECT id FROM traceroutes WHERE ts = ? AND device_name = ? AND target = ? LIMIT 1",
                          tuple(key)).fetchone()
            new = r["id"] if r else None
        if new is None:
            detail.pop("traceroute_id", None)
        else:
            detail["traceroute_id"] = new
    if "incident_id" in detail:
        new = _mapped(c, source_id, "incidents", detail.get("incident_id"))
        if new is None:
            detail.pop("incident_id", None)
        else:
            detail["incident_id"] = new
    row["detail_json"] = json.dumps(detail, ensure_ascii=False)


def _link_event_to_incidents(c, source_id: str, event_id: int, incident_ids: Any) -> None:
    """Fall-Verknüpfungen eines Ereignisses (``_incidents``: Quell-IDs der Störungsfälle)."""
    if not isinstance(incident_ids, list):
        return
    for src in incident_ids[:50]:
        dst = _mapped(c, source_id, "incidents", src)
        if dst is not None:
            c.execute("INSERT OR IGNORE INTO incident_events (incident_id, event_id) VALUES (?, ?)", (dst, event_id))


def _import_incident(c, source_id: str, rid: int, row: dict, raw: dict, now: float) -> bool:
    """Störungsfall übernehmen. Identität: Quell-PC + Quell-ID (der Titel ändert sich mit
    den Messwerten). Schon übernommen: Angaben aktualisieren, Verknüpfungen nachtragen.
    Sonst: hat der Server genau diesen Fall schon (Beginn + Titel), wird er zugeordnet,
    andernfalls neu angelegt, und zwar geschlossen (seine Diagnose läuft dort nicht mehr)."""
    if row.get("status") != "closed":
        row["status"] = "closed"
        row["closed_ts"] = row.get("closed_ts") or now
    dst = _mapped(c, source_id, "incidents", rid)
    if dst is not None:
        c.execute("""UPDATE incidents SET title = ?, closed_ts = COALESCE(?, closed_ts), cause_rule = ?,
                         confidence = ?, scope_json = ? WHERE id = ?""",
                  (row["title"], row.get("closed_ts"), row.get("cause_rule"), row.get("confidence"),
                   row.get("scope_json"), dst))
        _link_incident(c, dst, raw.get("_events"))
        return False
    where, params = _where_key(BY_NAME["incidents"], row)
    existing = c.execute(f"SELECT id FROM incidents WHERE {where} LIMIT 1", params).fetchone()
    if existing:
        dst, ok = existing["id"], False
    else:
        cur = c.execute(f"INSERT INTO incidents ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
        dst, ok = cur.lastrowid, True
    _remember(c, source_id, "incidents", rid, dst)
    _link_incident(c, dst, raw.get("_events"))
    return ok


def _link_incident(c, incident_id: int, event_keys: Any) -> None:
    if not isinstance(event_keys, list):
        return
    for key in event_keys:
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
            c.execute("INSERT INTO history_import_sources (source_id, source_name, started_ts) VALUES (?, ?, ?)",
                      (source_id, source_name, now))
        elif source_name and source_name != src["source_name"]:
            c.execute("UPDATE history_import_sources SET source_name = ? WHERE source_id = ?",
                      (source_name, source_id))
        prog = c.execute("SELECT last_rowid FROM history_import_progress WHERE source_id = ? AND tbl = ?",
                         (source_id, table)).fetchone()
        reset = 1 if (restart or spec.always_full) else 0
        last = 0 if (reset or not prog) else int(prog["last_rowid"])
        gapfill = spec.mode == "gapfill"
        own_from = _own_from(c, spec) if gapfill else None
        foreign = _foreign_ranges(c, source_id, spec) if gapfill else []
        gap_min = gap_max = None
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
                elif spec.name == "unifi_devices":
                    # Nur der Bestand (Name, Typ, Modell, IP), nicht der Betriebszustand des
                    # alten PCs: sonst hielte die Diagnose einen damals offline gemeldeten
                    # Switch für gerade ausgefallen. Den Zustand liefert die eigene Abfrage.
                    for col in ("state", "uptime", "satisfaction", "num_sta"):
                        row[col] = None
                    ok = _insert(c, spec, row, ignore=True) > 0
                else:
                    ok = _insert(c, spec, row, ignore=True) > 0
            elif spec.name == "incidents":
                ok = _import_incident(c, source_id, rid, row, raw, now)
            elif spec.mode == "dedupe":
                where, params = _where_key(spec, row)
                existing = c.execute(f"SELECT rowid AS id FROM {spec.name} WHERE {where} LIMIT 1", params).fetchone()
                if existing:
                    ok = False
                    if spec.name == "events":
                        _link_event_to_incidents(c, source_id, existing["id"], raw.get("_incidents"))
                else:
                    if spec.name in LIVE_EXCLUDED:
                        row["imported"] = 1   # Verlauf, aber kein aktueller Zustand für die Diagnose
                    if spec.name == "events":
                        _remap_event_refs(c, source_id, row, raw)
                    cur = c.execute(
                        f"INSERT INTO {spec.name} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
                    if spec.name == "events":
                        _link_event_to_incidents(c, source_id, cur.lastrowid, raw.get("_incidents"))
                    ok = True
            else:  # gapfill
                ts = row[spec.ts_column]
                scoped = _in_scope(spec, row)
                ok = not scoped or ((own_from is None or ts < own_from)
                                    and not any(lo <= ts <= hi for lo, hi in foreign))
                if ok:
                    where, params = _where_key(spec, row)
                    ok = c.execute(f"SELECT 1 FROM {spec.name} WHERE {where} LIMIT 1", params).fetchone() is None
                if ok:
                    if spec.name in LIVE_EXCLUDED:
                        row["imported"] = 1
                    _insert(c, spec, row)
                    if scoped:
                        gap_min = ts if gap_min is None else min(gap_min, ts)
                        gap_max = ts if gap_max is None else max(gap_max, ts)
            if ok:
                imported += 1
            else:
                skipped += 1
        c.execute(
            """INSERT INTO history_import_progress (source_id, tbl, last_rowid, last_ts, imported, skipped,
                                                   gap_min_ts, gap_max_ts)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_id, tbl) DO UPDATE SET
                   last_ts = CASE WHEN ? OR excluded.last_rowid > last_rowid THEN excluded.last_ts ELSE last_ts END,
                   last_rowid = CASE WHEN ? THEN excluded.last_rowid ELSE MAX(last_rowid, excluded.last_rowid) END,
                   imported = imported + excluded.imported, skipped = skipped + excluded.skipped,
                   gap_min_ts = MIN(COALESCE(gap_min_ts, excluded.gap_min_ts), COALESCE(excluded.gap_min_ts, gap_min_ts)),
                   gap_max_ts = MAX(COALESCE(gap_max_ts, excluded.gap_max_ts), COALESCE(excluded.gap_max_ts, gap_max_ts))""",
            (source_id, table, last, last_ts, imported, skipped, gap_min, gap_max, reset, reset))
    return {"imported": imported, "skipped": skipped, "last_rowid": last}


def _compact_imported_throughput(source_id: str) -> int:
    """Übernommene Rohwerte des internen Durchsatzes in die 5-min-Verdichtung bringen.

    Die Verdichtung des Servers (``repo_lan_throughput.compact``) arbeitet nur ab ihrer
    Marke; übernommene ältere Rohwerte würde sie nie sehen, und nach drei Tagen löscht
    die Aufbewahrung sie. Deshalb hier: jeder 5-min-Bucket unterhalb der Marke im
    Zeitraum dieser Quelle, für den es noch keine Verdichtung gibt (weder vom Server
    noch mitgeliefert), wird aus den Rohwerten gebildet. Wiederholbar: vorhandene
    Buckets bleiben, wie sie sind. Läuft beim Abschluss, wenn alle Stapel da sind."""
    from nc.db import repo_lan_throughput as lt
    from nc.db import repo_settings
    mark = repo_settings.get(lt._MARK_KEY)
    if mark is None:
        # Server hat noch nie verdichtet: compact() beginnt beim ältesten Rohwert und
        # überspringt dabei schon vorhandene (mitgelieferte) Buckets.
        return 0
    rng = query_one("SELECT gap_min_ts, gap_max_ts FROM history_import_progress WHERE source_id = ? AND tbl = ?",
                    (source_id, "lan_throughput"))
    if not rng or rng["gap_min_ts"] is None:
        return 0
    lo = (int(rng["gap_min_ts"]) // lt.BUCKET) * lt.BUCKET
    hi = min(float(mark), float(rng["gap_max_ts"]) + 1)
    if hi <= lo:
        return 0
    b = lt.BUCKET
    with tx() as c:
        cur = c.execute(
            f"""INSERT INTO lan_throughput_5m
                (ts, device_mac, port_idx, rx_avg_bps, tx_avg_bps, rx_max_bps, tx_max_bps, link_mbps)
                SELECT bk, device_mac, port_idx, rx_avg, tx_avg, rx_max, tx_max, link FROM (
                    SELECT CAST(ts / {b} AS INTEGER) * {b} AS bk, device_mac, port_idx,
                           AVG(rx_bps) AS rx_avg, AVG(tx_bps) AS tx_avg, MAX(rx_bps) AS rx_max,
                           MAX(tx_bps) AS tx_max, MAX(link_mbps) AS link
                    FROM lan_throughput WHERE ts >= ? AND ts < ?
                    GROUP BY bk, device_mac, port_idx) agg
                WHERE bk + {b} <= ? AND NOT EXISTS (
                    SELECT 1 FROM lan_throughput_5m f WHERE f.ts = agg.bk AND f.device_mac = agg.device_mac
                    AND f.port_idx IS agg.port_idx)""", (lo, hi, float(mark)))
        return cur.rowcount


def finish(source_id: str, source_name: str) -> dict:
    """Abschluss: Zeitpunkt merken und einmal im Ereignisprotokoll vermerken."""
    st = status(source_id)
    if st["started_ts"] is None:
        with tx() as c:
            c.execute("INSERT OR IGNORE INTO history_import_sources (source_id, source_name, started_ts) "
                      "VALUES (?, ?, ?)", (source_id, source_name, time.time()))
    first = st["finished_ts"] is None
    now = time.time()
    _compact_imported_throughput(source_id)
    with tx() as c:
        # Lückenfüller ohne Grenze (Server hatte vor dem ersten Import noch nichts): ab jetzt
        # ist der Server für diese Zeitreihen zuständig. Spätere Uploads (dieser oder anderer
        # PCs) füllen nur noch die Zeit davor.
        for spec in BY_NAME.values():
            if spec.mode == "gapfill" and _own_from(c, spec) is None:
                c.execute("UPDATE history_gapfill_bounds SET own_from = ? WHERE tbl = ?", (now, spec.name))
        c.execute("UPDATE history_import_sources SET finished_ts = ? WHERE source_id = ?", (now, source_id))
    if first:
        total = sum(t["imported"] for t in st["tables"].values())
        from nc.core.events import emit
        emit("server", "info", "system",
             f"Historie von '{source_name or source_id}' übernommen: {total} Einträge.",
             device_name=source_name or None, detail={"source_id": source_id, "tables": st["tables"]})
    return status(source_id)
