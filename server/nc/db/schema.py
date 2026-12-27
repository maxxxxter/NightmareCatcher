"""Versionierte Migrationen über PRAGMA user_version.

Jede Migration ist eine Funktion, die genau einmal läuft. Bestands-Datenbanken
aus v1.x haben user_version 0; Migration 1 bildet das v1.4-Schema idempotent
nach (inkl. der alten Umstellungen), Migration 2 bringt das 2.0-Datenmodell.

Neue Migrationen nur anhängen, nie bestehende ändern (Änderungswunsch Basis).
"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Callable

from nc.db.conn import lock

log = logging.getLogger("nc.db")

V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    device_name TEXT NOT NULL,
    floor TEXT NOT NULL,
    target_label TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    sent_count INTEGER NOT NULL,
    received_count INTEGER NOT NULL,
    loss_percent REAL NOT NULL,
    avg_latency_ms REAL,
    jitter_ms REAL,
    connection_type TEXT,
    wlan_signal_percent INTEGER,
    wlan_channel INTEGER
);
CREATE INDEX IF NOT EXISTS idx_measurements_ts ON measurements(ts);
CREATE INDEX IF NOT EXISTS idx_measurements_device ON measurements(device_name, target_label);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    source TEXT NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    device_name TEXT,
    floor TEXT,
    message TEXT NOT NULL,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS unifi_devices (
    device_mac TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    device_name TEXT,
    device_type TEXT,
    state INTEGER,
    model TEXT,
    uptime INTEGER,
    satisfaction REAL,
    num_sta INTEGER,
    ip TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_floor_map (
    device_mac TEXT PRIMARY KEY,
    floor TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual'
);

CREATE TABLE IF NOT EXISTS ping_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    target TEXT NOT NULL,
    rtt_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_ping_history_ts ON ping_history(target, ts);

CREATE TABLE IF NOT EXISTS speedtest_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    down_mbps REAL,
    up_mbps REAL,
    latency_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_speedtest_ts ON speedtest_history(ts);
"""

V2_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opened_ts REAL NOT NULL,
    closed_ts REAL,
    status TEXT NOT NULL DEFAULT 'open',          -- open | closed
    title TEXT NOT NULL,
    cause_rule TEXT,                               -- Regel-ID der Diagnose
    confidence REAL,                               -- 0..1
    scope_json TEXT                                -- {"floor":..,"devices":[..],"aps":[..],"area":..}
);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status, opened_ts);

CREATE TABLE IF NOT EXISTS incident_events (
    incident_id INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL,
    PRIMARY KEY (incident_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_incident_events_event ON incident_events(event_id);

CREATE TABLE IF NOT EXISTS clients (
    mac TEXT PRIMARY KEY,
    name TEXT,
    ip TEXT,
    is_wired INTEGER,
    ap_mac TEXT,
    switch_mac TEXT,
    switch_port INTEGER,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    is_known INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS client_samples (
    ts REAL NOT NULL,
    mac TEXT NOT NULL,
    rssi INTEGER,
    channel INTEGER,
    band TEXT,
    bssid TEXT,
    tx_rate_mbps REAL,
    source TEXT NOT NULL                           -- agent | unifi
);
CREATE INDEX IF NOT EXISTS idx_client_samples ON client_samples(mac, ts);

CREATE TABLE IF NOT EXISTS traceroutes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    device_name TEXT NOT NULL,
    target TEXT NOT NULL,
    trigger TEXT NOT NULL,                         -- anomaly | command | manual
    hops_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traceroutes_ts ON traceroutes(ts);

CREATE TABLE IF NOT EXISTS agent_commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_name TEXT NOT NULL,
    created_ts REAL NOT NULL,
    kind TEXT NOT NULL,                            -- traceroute | measure_now | ...
    payload_json TEXT,
    picked_ts REAL,
    done_ts REAL,
    result_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_commands_open ON agent_commands(device_name, picked_ts);

CREATE TABLE IF NOT EXISTS wan_context (
    ts REAL NOT NULL,
    source TEXT NOT NULL,                          -- unifi_gateway | speed_monitor | webhook
    up INTEGER,
    latency_ms REAL,
    down_bps REAL,
    up_bps REAL,
    loss_percent REAL,
    jitter_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_wan_context_ts ON wan_context(ts);

CREATE TABLE IF NOT EXISTS topology_links (
    child_mac TEXT PRIMARY KEY,
    parent_mac TEXT,
    port INTEGER,
    ts REAL NOT NULL
);

-- Interner Durchsatz (Tachos für Switches, Ports, APs; WAN-Durchsatz liegt beim Speed-Monitor).
-- port_idx NULL = Uplink des Geräts. Nur Uplinks und Ports mit up=true werden gespeichert.
CREATE TABLE IF NOT EXISTS lan_throughput (
    ts REAL NOT NULL,
    device_mac TEXT NOT NULL,
    port_idx INTEGER,
    rx_bps REAL,
    tx_bps REAL,
    link_mbps REAL
);
CREATE INDEX IF NOT EXISTS idx_lan_throughput ON lan_throughput(device_mac, port_idx, ts);
CREATE INDEX IF NOT EXISTS idx_lan_throughput_ts ON lan_throughput(ts);

-- Verdichtung auf 5-Minuten-Buckets (ts = Bucket-Anfang), erzeugt im Prune-Lauf.
CREATE TABLE IF NOT EXISTS lan_throughput_5m (
    ts REAL NOT NULL,
    device_mac TEXT NOT NULL,
    port_idx INTEGER,
    rx_avg_bps REAL,
    tx_avg_bps REAL,
    rx_max_bps REAL,
    tx_max_bps REAL,
    link_mbps REAL
);
CREATE INDEX IF NOT EXISTS idx_lan_throughput_5m ON lan_throughput_5m(device_mac, port_idx, ts);

CREATE TABLE IF NOT EXISTS notify_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    channel TEXT NOT NULL,                         -- mail | ntfy | telegram | gotify | webhook | mqtt
    incident_id INTEGER,
    status TEXT NOT NULL,                          -- sent | failed | suppressed
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_notify_log_ts ON notify_log(ts);
"""


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _m1_v14_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(V1_SCHEMA)
    if "source" not in _columns(conn, "device_floor_map"):
        conn.execute("ALTER TABLE device_floor_map ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
    _migrate_unifi_snapshots(conn)


def _migrate_unifi_snapshots(conn: sqlite3.Connection) -> None:
    """v1.3 -> v1.4: letzten Stand je Gerät aus der Roh-JSON-Tabelle übernehmen."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unifi_snapshots'"
    ).fetchone()
    if not exists:
        return
    rows = conn.execute(
        """SELECT s.* FROM unifi_snapshots s
           JOIN (SELECT device_mac, MAX(ts) AS max_ts FROM unifi_snapshots GROUP BY device_mac) latest
           ON s.device_mac = latest.device_mac AND s.ts = latest.max_ts"""
    ).fetchall()
    from nc.db.repo_unifi import _upsert_device_sql
    for r in rows:
        try:
            raw = json.loads(r["raw_json"]) if r["raw_json"] else {}
        except ValueError:
            raw = {}
        _upsert_device_sql(conn, r["ts"], r["device_mac"], r["device_name"], r["device_type"], r["state"], raw)
    conn.execute("DROP TABLE unifi_snapshots")


def _m2_v20_model(conn: sqlite3.Connection) -> None:
    conn.executescript(V2_SCHEMA)
    cols = _columns(conn, "measurements")
    for col, typ in (("rssi_dbm", "INTEGER"), ("band", "TEXT"), ("bssid", "TEXT"), ("tx_rate_mbps", "REAL")):
        if col not in cols:
            conn.execute(f"ALTER TABLE measurements ADD COLUMN {col} {typ}")


V21_ROLE_SCHEMA = """
-- Rollenwechsel (P14, Konzept 2.1 Regel 2). Auf dem PC, der Agent eines anderen
-- Servers wird: Rolle, Server-Adresse, Agent-Token, Stand des Hochladens.
CREATE TABLE IF NOT EXISTS role_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Auf dem Server: übernommene Historie je Quell-PC (feste Geräte-ID) ...
CREATE TABLE IF NOT EXISTS history_import_sources (
    source_id TEXT PRIMARY KEY,
    source_name TEXT,
    started_ts REAL NOT NULL,
    finished_ts REAL
);
-- ... und je Tabelle: höchste übernommene Quell-rowid (macht Wiederholungen harmlos).
CREATE TABLE IF NOT EXISTS history_import_progress (
    source_id TEXT NOT NULL,
    tbl TEXT NOT NULL,
    last_rowid INTEGER NOT NULL DEFAULT 0,
    last_ts REAL,                                  -- Zeit der Zeile mit last_rowid (erkennt neu vergebene rowids)
    imported INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    gap_min_ts REAL,                               -- Lückenfüller: Zeitraum der von dieser Quelle
    gap_max_ts REAL,                               -- übernommenen Werte (andere Quellen füllen ihn nicht)
    PRIMARY KEY (source_id, tbl)
);
-- Feste Zuordnung Quell-ID -> Server-ID je Quell-PC (Störungsfälle: ihr Titel ändert sich,
-- taugt also nicht als Schlüssel; Verweise der Ereignisse werden hierüber aufgelöst).
CREATE TABLE IF NOT EXISTS history_import_ids (
    source_id TEXT NOT NULL,
    tbl TEXT NOT NULL,
    src_id INTEGER NOT NULL,
    dst_id INTEGER NOT NULL,
    PRIMARY KEY (source_id, tbl, src_id)
);
-- Lückenfüller-Grenze je Tabelle, für alle Quellen gleich: erster eigener Wert des
-- Servers, ermittelt vor dem ersten Import in diese Tabelle (also ohne übernommene Zeilen).
-- NULL = Server hatte noch nichts; beim ersten Abschluss eines Uploads wird sie fest.
CREATE TABLE IF NOT EXISTS history_gapfill_bounds (
    tbl TEXT PRIMARY KEY,
    own_from REAL
);
"""


def _m3_v21_role_change(conn: sqlite3.Connection) -> None:
    conn.executescript(V21_ROLE_SCHEMA)
    # Von einem anderen PC übernommene Ereignisse (P14): zählen nicht für Diagnose und Mail-Bericht.
    # Ebenso übernommene Messwerte, Durchsatz und Internet-Kontext: Verlauf ja, aber kein
    # aktueller Zustand für die Diagnose.
    for tbl in ("events", "measurements", "lan_throughput", "wan_context"):
        if "imported" not in _columns(conn, tbl):
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN imported INTEGER NOT NULL DEFAULT 0")
    # Schlüssel-Abgleich beim Übernehmen (Messungen: Gerät + Ziel + Zeit; ohne ts im Index
    # würde jede Zeile alle Messungen dieses Paars durchsuchen).
    conn.execute("CREATE INDEX IF NOT EXISTS idx_measurements_key ON measurements(device_name, target_label, ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_incidents_opened ON incidents(opened_ts)")


MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _m1_v14_schema,
    _m2_v20_model,
    _m3_v21_role_change,
]

LATEST_VERSION = len(MIGRATIONS)


def current_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _has_tables(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone() is not None


def _backup(conn: sqlite3.Connection, target: str) -> None:
    """Sichert die Datenbank vor einer Migration (einmalig, eine vorhandene Sicherung bleibt)."""
    import os
    if os.path.exists(target):
        return
    try:
        dst = sqlite3.connect(target)
        try:
            conn.backup(dst)
        finally:
            dst.close()
        log.info("Datenbank vor der Migration gesichert: %s", target)
    except sqlite3.Error:
        log.exception("Sicherung vor der Migration fehlgeschlagen (%s)", target)


def migrate(conn: sqlite3.Connection, backup_path: str | None = None) -> int:
    """Führt alle ausstehenden Migrationen aus; gibt die neue Version zurück.
    backup_path: Datenbankdatei; bestehende Datenbanken werden vorher nach
    <backup_path>.v<alte Version>-backup gesichert (z. B. netdiag.db.v0-backup für v1.x)."""
    vacuum = False
    with lock:
        version = current_version(conn)
        if version > LATEST_VERSION:
            log.warning("Datenbank-Version %d ist neuer als diese App (%d)", version, LATEST_VERSION)
            return version
        if version < LATEST_VERSION and backup_path and _has_tables(conn):
            _backup(conn, f"{backup_path}.v{version}-backup")
        had_snapshots = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unifi_snapshots'").fetchone()
        for idx in range(version, LATEST_VERSION):
            step = MIGRATIONS[idx]
            log.info("Datenbank-Migration %d: %s", idx + 1, step.__name__)
            try:
                step(conn)
                conn.execute(f"PRAGMA user_version = {idx + 1}")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        vacuum = bool(had_snapshots)
        if vacuum:
            conn.execute("VACUUM")
        return current_version(conn)
