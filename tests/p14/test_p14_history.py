"""P14: Historie beim Rollenwechsel hochladen und auf dem Server übernehmen."""
import sqlite3
import time
from contextlib import contextmanager

import pytest

NOW = time.time()
SRC = "nc1-" + "a" * 24


# ------------------------------------------------------------------ Hilfen

@pytest.fixture()
def server_db(tmp_path, nc_db):
    """Zweite Datenbank (der neue Server) neben nc_db (der bisher lokale PC)."""
    from nc.db import schema
    c = sqlite3.connect(str(tmp_path / "server.db"), check_same_thread=False)
    c.row_factory = sqlite3.Row
    schema.migrate(c)
    yield c
    c.close()


@contextmanager
def use(conn_obj):
    """Lenkt nc.db.conn für die Dauer des Blocks auf eine andere Verbindung."""
    from nc.db import conn
    old = conn._conn
    conn._conn = conn_obj
    try:
        yield
    finally:
        conn._conn = old


class BridgeTransport:
    """Upload-Transport, der direkt den Importer auf der Server-DB aufruft."""

    def __init__(self, server_conn, fail_after=None):
        self.server_conn = server_conn
        self.fail_after = fail_after
        self.calls = 0
        self.batches = []

    def status(self, source_id):
        from nc.migration import importer
        with use(self.server_conn):
            return importer.status(source_id)

    def batch(self, payload):
        from nc.migration import importer
        from nc.migration.uploader import UploadError
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise UploadError("Server nicht erreichbar: ConnectError")
        self.batches.append((payload["table"], len(payload["rows"])))
        with use(self.server_conn):
            return importer.import_batch(payload["source"], payload["source_name"], payload["table"], payload["rows"],
                                         restart=bool(payload.get("restart")))

    def close(self):
        pass

    def finish(self, payload):
        from nc.migration import importer
        with use(self.server_conn):
            return importer.finish(payload["source"], payload["source_name"])


def seed_local(n_meas=5):
    """Historie des bisher lokalen PCs ('Buero')."""
    from nc.db.conn import tx
    with tx() as c:
        for i in range(n_meas):
            c.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                         received_count, loss_percent, avg_latency_ms) VALUES (?, 'Buero', 'EG', 'Gateway',
                         '192.168.1.1', 8, 8, 0, 2.5)""", (NOW - 3600 + i * 10,))
        c.execute("""INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json)
                     VALUES (?, 'Buero', '1.1.1.1', 'anomaly', '[{"hop":1}]')""", (NOW - 1800,))
        ev = c.execute("""INSERT INTO events (ts, source, severity, category, device_name, floor, message)
                          VALUES (?, 'agent', 'warning', 'packet_loss', 'Buero', 'EG', 'Verlust 5 %')""",
                       (NOW - 1700,)).lastrowid
        inc = c.execute("""INSERT INTO incidents (opened_ts, status, title, cause_rule, confidence)
                           VALUES (?, 'open', 'WLAN im EG', 'wifi_weak', 0.7)""", (NOW - 1700,)).lastrowid
        c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev))
        c.execute("""INSERT INTO clients (mac, name, ip, is_wired, first_seen, last_seen, is_known)
                     VALUES ('aa:aa:aa:aa:aa:01', 'Drucker', '192.168.1.20', 1, ?, ?, 1)""", (NOW - 86400, NOW - 60))
        c.execute("""INSERT INTO clients (mac, name, first_seen, last_seen, is_known)
                     VALUES ('aa:aa:aa:aa:aa:02', 'Handy', ?, ?, 0)""", (NOW - 7200, NOW - 30))
        c.execute("INSERT INTO device_floor_map (device_mac, floor, source) VALUES ('f0:00:00:00:00:01', 'OG', 'manual')")
        c.execute("INSERT INTO unifi_devices (device_mac, ts, device_name, device_type) "
                  "VALUES ('f0:00:00:00:00:01', ?, 'AP Flur', 'uap')", (NOW - 60,))
        for i in range(4):   # Durchsatz von vor 4 h bis vor 1 h
            c.execute("INSERT INTO lan_throughput (ts, device_mac, port_idx, rx_bps, tx_bps, link_mbps) "
                      "VALUES (?, 'f0:00:00:00:00:01', NULL, 1e6, 2e6, 1000)", (NOW - 4 * 3600 + i * 3600,))
        c.execute("INSERT INTO wan_context (ts, source, up, latency_ms) VALUES (?, 'unifi_gateway', 1, 12)",
                  (NOW - 600,))
        c.execute("INSERT INTO ping_history (ts, target, rtt_ms) VALUES (?, '1.1.1.1', 11.0)", (NOW - 500,))
        c.execute("INSERT INTO client_samples (ts, mac, rssi, source) VALUES (?, 'aa:aa:aa:aa:aa:02', -60, 'unifi')",
                  (NOW - 400,))
        c.execute("INSERT INTO settings (key, value) VALUES ('nur_lokal', '\"geheim\"')")


def server_rows(server_conn, sql, params=()):
    return [dict(r) for r in server_conn.execute(sql, params).fetchall()]


def switch_to_agent(token="t0k"):
    from nc.core import role
    from nc.settings import store
    store.update({"server_module_enabled": False})
    return role.switch_to_agent("192.168.1.10:8000", token)


@pytest.fixture()
def fixed_identity(monkeypatch):
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))


# ------------------------------------------------------------------ Upload + Import

def test_upload_moves_whole_history(nc_db, server_db, fixed_identity):
    from nc.migration import uploader
    seed_local()
    switch_to_agent()
    tr = BridgeTransport(server_db)
    progress = uploader.run_once(transport=tr)

    assert progress["measurements"]["imported"] == 5
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM measurements")[0]["n"] == 5
    assert server_rows(server_db, "SELECT device_name FROM traceroutes")[0]["device_name"] == "Buero"
    inc = server_rows(server_db, "SELECT * FROM incidents")
    assert len(inc) == 1 and inc[0]["status"] == "closed" and inc[0]["closed_ts"]   # offene kommen geschlossen an
    links = server_rows(server_db, "SELECT e.message FROM incident_events ie JOIN events e ON e.id = ie.event_id")
    assert links == [{"message": "Verlust 5 %"}]
    assert server_rows(server_db, "SELECT name, is_known FROM clients WHERE mac = 'aa:aa:aa:aa:aa:01'") == \
        [{"name": "Drucker", "is_known": 1}]
    assert server_rows(server_db, "SELECT floor FROM device_floor_map")[0]["floor"] == "OG"
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM lan_throughput")[0]["n"] == 4
    # Einstellungen (mit Zugangsdaten) bleiben auf dem alten PC
    assert server_rows(server_db, "SELECT * FROM settings WHERE key = 'nur_lokal'") == []
    # Abschluss vermerkt, einmal im Ereignisprotokoll
    src = server_rows(server_db, "SELECT * FROM history_import_sources")[0]
    assert src["source_id"] == SRC and src["source_name"] == "Buero" and src["finished_ts"]
    msgs = [r["message"] for r in server_rows(server_db, "SELECT message FROM events WHERE category = 'system'")]
    assert any("Historie von 'Buero' übernommen" in m for m in msgs)
    # lokal bleibt alles liegen
    from nc.db.conn import query
    assert query("SELECT COUNT(*) AS n FROM measurements")[0]["n"] == 5


def test_second_upload_adds_nothing(nc_db, server_db, fixed_identity):
    from nc.migration import uploader
    seed_local()
    switch_to_agent()
    uploader.run_once(transport=BridgeTransport(server_db))
    tr = BridgeTransport(server_db)
    uploader.run_once(transport=tr)
    # Bestand und Störungsfälle werden jedes Mal ganz geschickt (klein, wiederholbar); sonst meldet
    # der Server alles als vorhanden
    assert {t for t, _ in tr.batches} <= {"unifi_devices", "device_floor_map", "clients", "topology_links",
                                          "incidents"}
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM clients")[0]["n"] == 2
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM measurements")[0]["n"] == 5
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM events WHERE category = 'system'")[0]["n"] == 1


def test_interrupted_upload_resumes_without_duplicates(nc_db, server_db, fixed_identity, monkeypatch):
    from nc.migration import exporter, uploader
    from nc.migration.uploader import UploadError
    seed_local(n_meas=25)
    switch_to_agent()
    real = exporter.read_batch
    monkeypatch.setattr(exporter, "read_batch", lambda spec, after, **kw: real(spec, after, limit=4, **{
        k: v for k, v in kw.items() if k != "limit"}))
    with pytest.raises(UploadError):
        uploader.run_once(transport=BridgeTransport(server_db, fail_after=6))
    n_mid = server_rows(server_db, "SELECT COUNT(*) AS n FROM measurements")[0]["n"]
    assert 0 < n_mid < 25 or n_mid == 0
    uploader.run_once(transport=BridgeTransport(server_db))
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM measurements")[0]["n"] == 25


def test_repeated_batch_is_ignored(nc_db, server_db):
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    rows = exporter.read_batch(BY_NAME["measurements"], 0)
    with use(server_db):
        first = importer.import_batch(SRC, "Buero", "measurements", rows)
        again = importer.import_batch(SRC, "Buero", "measurements", rows)
    assert first["imported"] == 5 and again == {"imported": 0, "skipped": 5, "last_rowid": first["last_rowid"]}


def test_dedupe_against_existing_server_rows(nc_db, server_db):
    """Hat der PC früher schon als Agent an diesen Server gemeldet, kommen dieselben
    Messungen nicht doppelt."""
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    t0 = NOW - 3600
    server_db.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                         received_count, loss_percent) VALUES (?, 'Buero', 'EG', 'Gateway', '192.168.1.1', 8, 8, 0)""",
                      (t0,))
    server_db.commit()
    rows = exporter.read_batch(BY_NAME["measurements"], 0)
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "measurements", rows)
    assert res["imported"] == 4 and res["skipped"] == 1


def test_gapfill_only_before_server_start(nc_db, server_db):
    """UniFi-Zeitreihen: nur die Zeit vor dem ersten eigenen Wert des Servers."""
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    server_db.execute("INSERT INTO lan_throughput (ts, device_mac, rx_bps, tx_bps) VALUES (?, 'f0:00:00:00:00:01', 5, 5)",
                      (NOW - 2.5 * 3600,))
    server_db.commit()
    rows = exporter.read_batch(BY_NAME["lan_throughput"], 0)
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "lan_throughput", rows)
    # lokal: -4 h, -3 h, -2 h, -1 h; Server ab -2,5 h -> nur -4 h und -3 h kommen dazu
    assert res == {"imported": 2, "skipped": 2, "last_rowid": res["last_rowid"]}
    ts = sorted(r["ts"] for r in server_rows(server_db, "SELECT ts FROM lan_throughput"))
    assert ts[-1] == NOW - 2.5 * 3600 and len(ts) == 3


def test_gapfill_cutoff_stays_fixed(nc_db, server_db):
    """Neue eigene Werte des Servers während des Hochladens verschieben die Grenze nicht."""
    from nc.migration import importer
    with use(server_db):
        importer.import_batch(SRC, "Buero", "ping_history",
                              [{"_rowid": 1, "ts": NOW - 900, "target": "1.1.1.1", "rtt_ms": 10.0}])
    server_db.execute("INSERT INTO ping_history (ts, target, rtt_ms) VALUES (?, '1.1.1.1', 9)", (NOW - 100,))
    server_db.commit()
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "ping_history",
                                    [{"_rowid": 2, "ts": NOW - 50, "target": "1.1.1.1", "rtt_ms": 12.0}])
    assert res["imported"] == 1   # Server hatte beim ersten Stapel nichts: Grenze bleibt "alles"


def test_merge_keeps_server_values(nc_db, server_db):
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    server_db.execute("""INSERT INTO clients (mac, name, first_seen, last_seen, is_known)
                         VALUES ('aa:aa:aa:aa:aa:01', 'Drucker Flur', ?, ?, 0)""", (NOW - 3600, NOW))
    server_db.execute("INSERT INTO device_floor_map (device_mac, floor, source) VALUES ('f0:00:00:00:00:01', 'EG', 'manual')")
    server_db.commit()
    cl, fl = exporter.read_batch(BY_NAME["clients"], 0), exporter.read_batch(BY_NAME["device_floor_map"], 0)
    with use(server_db):
        importer.import_batch(SRC, "Buero", "clients", cl)
        importer.import_batch(SRC, "Buero", "device_floor_map", fl)
    c = server_rows(server_db, "SELECT * FROM clients WHERE mac = 'aa:aa:aa:aa:aa:01'")[0]
    assert c["name"] == "Drucker Flur"            # Server-Name bleibt
    assert c["first_seen"] == NOW - 86400         # früheres erstes Sehen
    assert c["last_seen"] == NOW and c["is_known"] == 1
    assert server_rows(server_db, "SELECT floor FROM device_floor_map")[0]["floor"] == "EG"
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM clients")[0]["n"] == 2


def test_import_rejects_bad_rows(nc_db, server_db):
    from nc.migration import importer
    rows = [
        {"_rowid": 1, "ts": NOW, "device_name": "X"},                                    # Pflichtspalten fehlen
        {"_rowid": 2, "ts": NOW + 86400, "source": "agent", "severity": "info", "category": "system",
         "message": "Zukunft"},                                                           # Zeit in der Zukunft
        {"_rowid": 3, "ts": NOW, "source": "agent", "severity": "info", "category": "system",
         "message": {"kein": "text"}},                                                    # falscher Typ
        {"_rowid": "4", "ts": NOW, "source": "agent", "severity": "info", "category": "system", "message": "x"},
        {"_rowid": 5, "ts": NOW, "source": "agent", "severity": "info", "category": "system", "message": "ok",
         "id": 999, "unbekannt": 1},                                                      # Zusatzspalten ignoriert
    ]
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "events", rows)
    assert res["imported"] == 1 and res["skipped"] == 4
    ev = server_rows(server_db, "SELECT id, message FROM events")
    assert ev[0]["message"] == "ok" and ev[0]["id"] != 999


def test_imported_events_do_not_notify(nc_db, server_db):
    from nc.core import events
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    seen = []
    events.add_listener(seen.append)
    try:
        rows = exporter.read_batch(BY_NAME["events"], 0)
        with use(server_db):
            importer.import_batch(SRC, "Buero", "events", rows)
    finally:
        events._listeners.remove(seen.append) if seen.append in events._listeners else None
    assert seen == []


def test_batches_respect_size_limit(nc_db):
    from nc.db.conn import tx
    from nc.migration import exporter
    from nc.migration.tables import BY_NAME
    big = '[' + ','.join(['{"hop":1,"ip":"192.168.1.1","rtt_ms":[1,2,3]}'] * 300) + ']'
    with tx() as c:
        for i in range(60):
            c.execute("INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) "
                      "VALUES (?, 'Buero', '1.1.1.1', 'anomaly', ?)", (NOW - i, big))
    batch = exporter.read_batch(BY_NAME["traceroutes"], 0)
    import json
    assert 0 < len(batch) < 60 and len(json.dumps(batch)) < 512 * 1024


# ------------------------------------------------------------------ Server-API

def _batch(rows, table="measurements"):
    return {"source": SRC, "source_name": "Buero", "table": table, "rows": rows}


def test_api_requires_server_module(stage_local, clients):
    _, local = clients
    r = local.get("/api/v2/migration/history", params={"source": SRC})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "server_module_required"


def test_api_checks_agent_token(clients):
    from nc.settings import store
    remote, _ = clients
    store.update({"agent_token": "geheim"})
    assert remote.get("/api/v2/migration/history", params={"source": SRC}).status_code == 401
    r = remote.get("/api/v2/migration/history", params={"source": SRC}, headers={"X-Agent-Token": "geheim"})
    assert r.status_code == 200 and r.json()["tables"] == {}


def test_api_batch_and_finish(clients):
    remote, _ = clients
    row = {"_rowid": 1, "ts": NOW - 10, "device_name": "Buero", "floor": "EG", "target_label": "Gateway",
           "target_ip": "192.168.1.1", "sent_count": 4, "received_count": 4, "loss_percent": 0}
    r = remote.post("/api/v2/migration/history/batch", json=_batch([row]))
    assert r.status_code == 200 and r.json() == {"imported": 1, "skipped": 0, "last_rowid": 1}
    st = remote.get("/api/v2/migration/history", params={"source": SRC}).json()
    assert st["tables"]["measurements"]["last_rowid"] == 1
    r = remote.post("/api/v2/migration/history/finish", json={"source": SRC, "source_name": "Buero"})
    assert r.status_code == 200 and r.json()["finished_ts"]
    imports = remote.get("/api/v2/migration/imports").json()
    assert imports[0]["source_name"] == "Buero"


def test_api_rejects_unknown_table_and_bad_source(clients):
    remote, _ = clients
    assert remote.post("/api/v2/migration/history/batch", json=_batch([], table="settings")).status_code == 422
    bad = dict(_batch([]), source="../etc")
    assert remote.post("/api/v2/migration/history/batch", json=bad).status_code == 422
    many = _batch([{"_rowid": i} for i in range(1, 502)])
    assert remote.post("/api/v2/migration/history/batch", json=many).status_code == 422


# ------------------------------------------------------------------ Codex-Funde, 2. Runde

def test_imported_events_are_marked_and_ignored_by_live_consumers(nc_db, server_db):
    """Übernommene Ereignisse tragen imported=1; Diagnose-Schnappschuss und Mail-Bericht
    lassen sie aus (sonst öffnete ein importiertes device_offline einen neuen Fall)."""
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    seed_local()
    rows = exporter.read_batch(BY_NAME["events"], 0)
    for r in rows:
        r["ts"] = NOW - 5   # ganz frisch, mitten im Diagnose-Fenster
    with use(server_db):
        importer.import_batch(SRC, "Buero", "events", rows)
        from nc.db import repo_events
        from nc.diagnosis import snapshot
        assert all(e["imported"] for e in repo_events.search(NOW - 60, until_ts=NOW + 1, limit=50))
        snap = snapshot.build(now=NOW + 1)
        assert snap.events == []


def test_mail_report_skips_imported(nc_db, monkeypatch):
    from nc.db.conn import tx
    from nc.notify import mail_report, mailer
    with tx() as c:
        c.execute("INSERT INTO events (ts, source, severity, category, message, imported) "
                  "VALUES (?, 'agent', 'warning', 'packet_loss', 'alt', 1)", (NOW - 10,))
        c.execute("INSERT INTO events (ts, source, severity, category, message) "
                  "VALUES (?, 'agent', 'warning', 'packet_loss', 'neu')", (NOW - 5,))
    seen = {}
    monkeypatch.setattr(mailer, "build_report", lambda events, **kw: (seen.setdefault("e", events), ("s", "b"))[1])
    monkeypatch.setattr(mailer, "send_mail", lambda *a, **k: None)
    from nc.settings import store
    mail_report.send_report(store.get_all(mask_secrets=False), NOW)
    assert [e["message"] for e in seen["e"]] == ["neu"]


def test_reused_rowids_restart_table(nc_db, server_db, fixed_identity):
    """Tabelle ohne AUTOINCREMENT wird geleert und füllt sich neu (rowids ab 1): beim
    nächsten Hochladen zum selben Server kommen die neuen Zeilen trotzdem an."""
    from nc.db.conn import tx
    from nc.migration import uploader
    with tx() as c:
        for i in range(5):
            c.execute("INSERT INTO wan_context (ts, source, up) VALUES (?, 'unifi_gateway', 1)", (NOW - 9000 + i,))
    switch_to_agent()
    uploader.run_once(transport=BridgeTransport(server_db))
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM wan_context")[0]["n"] == 5
    with tx() as c:
        c.execute("DELETE FROM wan_context")
        for i in range(3):
            c.execute("INSERT INTO wan_context (ts, source, up) VALUES (?, 'unifi_gateway', 0)", (NOW - 100 + i,))
    from nc.migration import exporter
    from nc.migration.tables import BY_NAME
    assert exporter.max_rowid(BY_NAME["wan_context"]) == 3   # rowids neu vergeben
    uploader.run_once(transport=BridgeTransport(server_db))
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM wan_context")[0]["n"] == 8


def test_restart_does_not_duplicate_gapfill_rows(nc_db, server_db):
    from nc.migration import importer
    row = {"_rowid": 1, "ts": NOW - 500, "target": "1.1.1.1", "rtt_ms": 10.0}
    with use(server_db):
        importer.import_batch(SRC, "Buero", "ping_history", [row])
        res = importer.import_batch(SRC, "Buero", "ping_history", [row], restart=True)
    assert res["imported"] == 0
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM ping_history")[0]["n"] == 1


def test_batch_budget_counts_utf8_bytes(nc_db):
    """Nicht-ASCII-Text: das Budget zählt Bytes, sonst würde der Stapel über 512 KB groß."""
    import json

    from nc.db.conn import tx
    from nc.migration import exporter
    from nc.migration.tables import BY_NAME, TARGET_BATCH_BYTES
    msg = "网络故障" * 450   # 1800 CJK-Zeichen, ca. 5,4 KB UTF-8
    with tx() as c:
        for i in range(200):
            c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', 'info', "
                      "'system', ?)", (NOW - i, msg))
    batch = exporter.read_batch(BY_NAME["events"], 0)
    body = json.dumps({"source": SRC, "source_name": "Buero", "table": "events", "rows": batch},
                      ensure_ascii=False).encode("utf-8")
    assert 0 < len(batch) < 200 and len(body) <= TARGET_BATCH_BYTES + 1024


def test_oversized_single_row_advances_cursor(nc_db, server_db):
    from nc.db.conn import tx
    from nc.migration import exporter, importer
    from nc.migration.tables import BY_NAME
    with tx() as c:
        c.execute("INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) "
                  "VALUES (?, 'Buero', '1.1.1.1', 'anomaly', ?)", (NOW - 9, "[" + "1," * 400_000 + "1]"))
        c.execute("INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) "
                  "VALUES (?, 'Buero', '1.1.1.1', 'anomaly', '[]')", (NOW - 8,))
    batch = exporter.read_batch(BY_NAME["traceroutes"], 0)
    assert batch[0] == {"_rowid": 1} and batch[1]["_rowid"] == 2
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "traceroutes", batch)
    assert res == {"imported": 1, "skipped": 1, "last_rowid": 2}


def test_unlimited_cutoff_becomes_finite_after_finish(nc_db, server_db):
    """Server hatte beim ersten Upload noch nichts: nach dem Abschluss ist er zuständig,
    spätere Uploads überlappen seine eigene Kurve nicht."""
    from nc.migration import importer
    with use(server_db):
        importer.import_batch(SRC, "Buero", "wan_context", [{"_rowid": 1, "ts": NOW - 900, "source": "unifi_gateway"}])
        importer.finish(SRC, "Buero")
    import time as _t
    later = _t.time() + 1
    server_db.execute("INSERT INTO wan_context (ts, source) VALUES (?, 'unifi_gateway')", (later,))
    server_db.commit()
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "wan_context",
                                    [{"_rowid": 2, "ts": later + 0.5, "source": "unifi_gateway"}])
    assert res["imported"] == 0


def test_agent_wlan_samples_are_deduplicated_not_cut(nc_db, server_db):
    """Eigene WLAN-Werte eines PCs (Quelle agent) sind keine UniFi-Kurve: sie kommen auch
    nach dem ersten eigenen Wert des Servers, nur UniFi-Werte gelten als Lückenfüller."""
    from nc.migration import importer
    server_db.execute("INSERT INTO client_samples (ts, mac, rssi, source) VALUES (?, 'aa:aa:aa:aa:aa:09', -50, 'unifi')",
                      (NOW - 3000,))
    server_db.commit()
    rows = [
        {"_rowid": 1, "ts": NOW - 2000, "mac": "aa:aa:aa:aa:aa:01", "rssi": -61, "source": "agent"},
        {"_rowid": 2, "ts": NOW - 2000, "mac": "aa:aa:aa:aa:aa:01", "rssi": -62, "source": "unifi"},
        {"_rowid": 3, "ts": NOW - 4000, "mac": "aa:aa:aa:aa:aa:01", "rssi": -63, "source": "unifi"},
    ]
    with use(server_db):
        res = importer.import_batch(SRC, "Buero", "client_samples", rows)
        again = importer.import_batch(SRC, "Buero", "client_samples", rows[:1], restart=True)
    assert res["imported"] == 2 and res["skipped"] == 1   # agent-Wert und alter UniFi-Wert
    assert again["imported"] == 0                          # Schlüssel schon da
    got = {(r["source"], r["rssi"]) for r in server_rows(server_db, "SELECT * FROM client_samples WHERE mac = "
                                                                    "'aa:aa:aa:aa:aa:01'")}
    assert got == {("agent", -61), ("unifi", -63)}


def test_gapfill_bound_ignores_earlier_imports(nc_db, server_db):
    """Die Grenze ist der erste EIGENE Wert des Servers, nicht der früheste übernommene;
    den Zeitraum, den schon ein anderer PC gefüllt hat, füllt ein zweiter nicht noch einmal."""
    from nc.migration import importer
    other = "nc1-" + "b" * 24
    server_db.execute("INSERT INTO ping_history (ts, target, rtt_ms) VALUES (?, '1.1.1.1', 9)", (NOW - 1000,))
    server_db.commit()
    with use(server_db):
        a = importer.import_batch(SRC, "Buero", "ping_history",
                                  [{"_rowid": 1, "ts": NOW - 6000, "target": "1.1.1.1", "rtt_ms": 10.0},
                                   {"_rowid": 2, "ts": NOW - 5000, "target": "1.1.1.1", "rtt_ms": 10.0}])
        b = importer.import_batch(other, "Keller", "ping_history",
                                  [{"_rowid": 1, "ts": NOW - 5500, "target": "1.1.1.1", "rtt_ms": 20.0},   # A's Zeitraum
                                   {"_rowid": 2, "ts": NOW - 3000, "target": "1.1.1.1", "rtt_ms": 20.0},   # Lücke
                                   {"_rowid": 3, "ts": NOW - 500, "target": "1.1.1.1", "rtt_ms": 20.0}])   # Server
    assert a["imported"] == 2
    assert b == {"imported": 1, "skipped": 2, "last_rowid": 3}
    ts = sorted(r["ts"] for r in server_rows(server_db, "SELECT ts FROM ping_history"))
    assert ts == [NOW - 6000, NOW - 5000, NOW - 3000, NOW - 1000]


def test_imported_raw_throughput_is_compacted_below_server_mark(nc_db, server_db):
    """Server hat schon über die übernommenen Rohwerte hinaus verdichtet: beim Abschluss
    entsteht ihre 5-min-Verdichtung trotzdem (sonst wären sie nach drei Tagen weg);
    mitgelieferte Verdichtungen bleiben, wie sie sind."""
    from nc.db import repo_lan_throughput as lt
    from nc.migration import importer
    base = (int(NOW - 7200) // 300) * 300
    server_db.execute("INSERT INTO lan_throughput (ts, device_mac, rx_bps, tx_bps) VALUES (?, 'f0:00:00:00:00:01', 1, 1)",
                      (NOW - 600,))
    server_db.commit()
    with use(server_db):
        lt.compact(NOW)                       # Marke liegt jetzt bei NOW (abgerundet)
        importer.import_batch(SRC, "Buero", "lan_throughput_5m",
                              [{"_rowid": 1, "ts": base, "device_mac": "f0:00:00:00:00:02", "rx_avg_bps": 777.0}])
        importer.import_batch(SRC, "Buero", "lan_throughput", [
            {"_rowid": 1, "ts": base + 10, "device_mac": "f0:00:00:00:00:02", "rx_bps": 100.0, "tx_bps": 1.0},
            {"_rowid": 2, "ts": base + 310, "device_mac": "f0:00:00:00:00:02", "rx_bps": 200.0, "tx_bps": 1.0},
            {"_rowid": 3, "ts": base + 320, "device_mac": "f0:00:00:00:00:02", "rx_bps": 400.0, "tx_bps": 1.0}])
        importer.finish(SRC, "Buero")
        importer.finish(SRC, "Buero")         # wiederholt: nichts doppelt
    rows = server_rows(server_db, "SELECT ts, rx_avg_bps FROM lan_throughput_5m WHERE device_mac = "
                                  "'f0:00:00:00:00:02' ORDER BY ts")
    assert [(r["ts"], r["rx_avg_bps"]) for r in rows] == [(base, 777.0), (base + 300, 300.0)]


def test_compaction_skips_uploaded_aggregates(nc_db, server_db):
    """Server hat noch nie verdichtet: die normale Verdichtung legt mitgelieferte Buckets
    nicht noch einmal an."""
    from nc.db import repo_lan_throughput as lt
    from nc.migration import importer
    base = (int(NOW - 7200) // 300) * 300
    with use(server_db):
        importer.import_batch(SRC, "Buero", "lan_throughput_5m",
                              [{"_rowid": 1, "ts": base, "device_mac": "f0:00:00:00:00:02", "rx_avg_bps": 777.0}])
        importer.import_batch(SRC, "Buero", "lan_throughput",
                              [{"_rowid": 1, "ts": base + 10, "device_mac": "f0:00:00:00:00:02", "rx_bps": 100.0},
                               {"_rowid": 2, "ts": base + 310, "device_mac": "f0:00:00:00:00:02", "rx_bps": 200.0}])
        importer.finish(SRC, "Buero")
        lt.compact(NOW)
        lt.compact(NOW)
    rows = server_rows(server_db, "SELECT ts, rx_avg_bps FROM lan_throughput_5m WHERE device_mac = "
                                  "'f0:00:00:00:00:02' ORDER BY ts")
    assert [(r["ts"], r["rx_avg_bps"]) for r in rows] == [(base, 777.0), (base + 300, 200.0)]


def test_event_references_are_remapped_to_server_ids(nc_db, server_db):
    """Traceroutes und Störungsfälle bekommen auf dem Server neue IDs; Ereignisse, die auf
    sie verweisen, zeigen danach auf die übernommenen Einträge, nicht auf fremde."""
    import json

    from nc.db.conn import tx
    from nc.migration import exporter, importer
    from nc.migration.tables import TABLES
    server_db.execute("INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) "
                      "VALUES (?, 'Keller', '9.9.9.9', 'manual', '[]')", (NOW - 50,))
    server_db.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'closed', 'Fremder Fall')",
                      (NOW - 40,))
    server_db.commit()
    with tx() as c:
        tr = c.execute("INSERT INTO traceroutes (ts, device_name, target, trigger, hops_json) "
                       "VALUES (?, 'Buero', '1.1.1.1', 'anomaly', '[]')", (NOW - 900,)).lastrowid
        inc = c.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'closed', 'WLAN schwach')",
                        (NOW - 800,)).lastrowid
        c.execute("INSERT INTO events (ts, source, severity, category, device_name, message, detail_json) "
                  "VALUES (?, 'agent', 'info', 'traceroute', 'Buero', 'Traceroute', ?)",
                  (NOW - 899, json.dumps({"traceroute_id": tr, "trigger": "anomaly"})))
        c.execute("INSERT INTO events (ts, source, severity, category, message, detail_json) "
                  "VALUES (?, 'server', 'warning', 'diagnosis', 'Störung erkannt', ?)",
                  (NOW - 799, json.dumps({"incident_id": inc})))
    assert (tr, inc) == (1, 1)
    batches = [(spec.name, exporter.read_batch(spec, 0)) for spec in TABLES]
    with use(server_db):
        for name, rows in batches:
            importer.import_batch(SRC, "Buero", name, rows)
    new_tr = server_rows(server_db, "SELECT id FROM traceroutes WHERE device_name = 'Buero'")[0]["id"]
    new_inc = server_rows(server_db, "SELECT id FROM incidents WHERE title = 'WLAN schwach'")[0]["id"]
    assert new_tr != 1 and new_inc != 1
    det = {r["category"]: json.loads(r["detail_json"]) for r in server_rows(
        server_db, "SELECT category, detail_json FROM events WHERE imported = 1")}
    assert det["traceroute"]["traceroute_id"] == new_tr
    assert det["diagnosis"] == {"incident_id": new_inc}


def test_imported_device_inventory_carries_no_live_state(nc_db, server_db):
    """Ein übernommenes Gerät, das der Server noch nicht kennt, darf keinen „gerade offline“-
    Befund auslösen: Bestand ja, Betriebszustand nein."""
    from nc.migration import importer
    rows = [{"_rowid": 1, "device_mac": "f0:00:00:00:00:07", "ts": NOW - 10, "device_name": "Switch OG",
             "device_type": "usw", "state": 0, "model": "US8", "uptime": 5, "satisfaction": 10.0, "num_sta": 3}]
    with use(server_db):
        importer.import_batch(SRC, "Buero", "unifi_devices", rows)
    d = server_rows(server_db, "SELECT * FROM unifi_devices WHERE device_mac = 'f0:00:00:00:00:07'")[0]
    assert (d["device_name"], d["model"]) == ("Switch OG", "US8")
    # state None: rules.rule_device_offline wertet das Gerät nicht als offline
    assert (d["state"], d["uptime"], d["satisfaction"], d["num_sta"]) == (None, None, None, None)


def test_imported_recent_rows_are_not_live_state(nc_db, server_db):
    """Nur Minuten alte übernommene Messwerte, Durchsatz und Internet-Kontext: Verlauf ja,
    aber kein aktueller Zustand für die Diagnose (erst ein echter Report zählt)."""
    import time as _t

    from nc.diagnosis import snapshot
    from nc.migration import importer
    now = _t.time()
    with use(server_db):
        importer.import_batch(SRC, "Buero", "measurements", [
            {"_rowid": 1, "ts": now - 30, "device_name": "Buero", "floor": "EG", "target_label": "Gateway",
             "target_ip": "192.168.1.1", "sent_count": 8, "received_count": 4, "loss_percent": 50.0,
             "rssi_dbm": -90, "connection_type": "wlan"}])
        importer.import_batch(SRC, "Buero", "lan_throughput", [
            {"_rowid": 1, "ts": now - 30, "device_mac": "f0:00:00:00:00:01", "rx_bps": 9.9e8, "tx_bps": 1.0,
             "link_mbps": 1000}])
        importer.import_batch(SRC, "Buero", "wan_context", [
            {"_rowid": 1, "ts": now - 30, "source": "unifi_gateway", "up": 0}])
        assert server_rows(server_db, "SELECT imported FROM measurements")[0]["imported"] == 1
        snap = snapshot.build(now)
    assert "Buero" not in snap.agents
    assert snap.uplinks == [] and snap.wan is None


def test_imported_newer_sample_does_not_hide_live_report(nc_db, server_db):
    """Ein übernommener, jüngerer Messwert verdrängt den noch frischen echten Report nicht."""
    import time as _t

    from nc.diagnosis import snapshot
    from nc.migration import importer
    now = _t.time()
    server_db.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                         received_count, loss_percent) VALUES (?, 'Buero', 'EG', 'Gateway', '192.168.1.1', 8, 4, 50)""",
                      (now - 20,))
    server_db.execute("INSERT INTO wan_context (ts, source, up) VALUES (?, 'unifi_gateway', 1)", (now - 20,))
    server_db.commit()
    with use(server_db):
        importer.import_batch(SRC, "Buero", "measurements", [
            {"_rowid": 1, "ts": now - 10, "device_name": "Buero", "floor": "EG", "target_label": "Gateway",
             "target_ip": "192.168.1.1", "sent_count": 8, "received_count": 8, "loss_percent": 0.0}])
        importer.import_batch(SRC, "Buero", "wan_context", [
            {"_rowid": 1, "ts": now - 10, "source": "unifi_gateway", "up": 0}])
        snap = snapshot.build(now)
    t = snap.agents["Buero"].targets[0]
    assert t.loss_percent == 50.0
    assert snap.wan is not None and snap.wan["up"] is True


def test_second_upload_adds_new_incident_links(nc_db, server_db, monkeypatch):
    """Nach einer Zeit mit eigener Auswertung hängen am selben Störungsfall neue Ereignisse:
    der zweite Upload trägt deren Verknüpfungen am schon übernommenen Fall nach."""
    from nc.db.conn import tx
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    with tx() as c:
        inc = c.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'open', 'WLAN schwach')",
                        (NOW - 900,)).lastrowid
        ev = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', 'warning', "
                       "'packet_loss', 'Verlust 1')", (NOW - 890,)).lastrowid
        c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev))
    switch_to_agent()
    uploader.run_once(BridgeTransport(server_db))
    with tx() as c:
        ev2 = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', 'warning', "
                        "'packet_loss', 'Verlust 2')", (NOW - 500,)).lastrowid
        c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev2))
    uploader.run_once(BridgeTransport(server_db))
    n = server_rows(server_db, "SELECT COUNT(*) AS n FROM incident_events ie JOIN incidents i ON i.id = ie.incident_id "
                               "WHERE i.title = 'WLAN schwach'")[0]["n"]
    assert n == 2
    assert server_rows(server_db, "SELECT COUNT(*) AS n FROM incidents WHERE title = 'WLAN schwach'")[0]["n"] == 1


def test_large_incident_keeps_all_event_links(nc_db, server_db, fixed_identity):
    """Ein langer Störungsfall mit mehr als 1000 Ereignissen: alle Verknüpfungen kommen an."""
    from nc.db.conn import tx
    from nc.migration import uploader
    with tx() as c:
        inc = c.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'closed', 'Lang')",
                        (NOW - 9000,)).lastrowid
        for i in range(1200):
            ev = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', "
                           "'warning', 'packet_loss', ?)", (NOW - 8000 + i, f"Verlust {i}")).lastrowid
            c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev))
    switch_to_agent()
    uploader.run_once(BridgeTransport(server_db))
    n = server_rows(server_db, "SELECT COUNT(*) AS n FROM incident_events ie JOIN incidents i ON i.id = ie.incident_id "
                               "WHERE i.title = 'Lang'")[0]["n"]
    assert n == 1200


def test_snapshot_limit_counts_live_events_only(nc_db, server_db):
    """Viele übernommene Ereignisse verdrängen ein echtes Ereignis nicht aus dem Diagnose-Fenster."""
    import time as _t

    from nc.diagnosis import snapshot
    from nc.migration import importer
    now = _t.time()
    server_db.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'bridge', 'critical', "
                      "'bridge_alert', 'WAN1 offline')", (now - 600,))
    server_db.commit()
    rows = [{"_rowid": i + 1, "ts": now - 300 + i * 0.1, "source": "agent", "severity": "info", "category": "system",
             "message": f"alt {i}"} for i in range(2100)]
    with use(server_db):
        for k in range(0, len(rows), 500):
            importer.import_batch(SRC, "Buero", "events", rows[k:k + 500])
        snap = snapshot.build(now)
    assert any(e["message"] == "WAN1 offline" for e in snap.events)


def test_oversized_incident_link_list_is_trimmed_not_dropped(nc_db):
    from nc.db.conn import tx
    from nc.migration import exporter
    from nc.migration.tables import BY_NAME
    with tx() as c:
        inc = c.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'closed', 'Gross')",
                        (NOW - 9000,)).lastrowid
        for i in range(160):
            ev = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', "
                           "'warning', 'packet_loss', ?)", (NOW - 8000 + i, f"{i} " + "x" * 2000)).lastrowid
            c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev))
    row = exporter.read_batch(BY_NAME["incidents"], 0)[0]
    assert row["title"] == "Gross" and 0 < len(row["_events"]) < 160


def test_imported_wan_up_does_not_clear_live_outage(nc_db, server_db):
    import time as _t

    from nc.diagnosis import snapshot
    from nc.migration import importer
    now = _t.time()
    server_db.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'server', 'critical', "
                      "'wan_status', 'Internet weg')", (now - 120,))
    server_db.commit()
    with use(server_db):
        importer.import_batch(SRC, "Buero", "wan_context", [
            {"_rowid": 1, "ts": now - 30, "source": "unifi_gateway", "up": 1}])
        snap = snapshot.build(now)
    assert any(e["message"] == "Internet weg" for e in snap.events)


def test_incident_title_change_keeps_one_server_incident(nc_db, server_db, fixed_identity):
    """Der Titel eines Falls ändert sich mit den Messwerten: ein zweiter Upload erkennt ihn
    über Quell-PC + Quell-ID wieder, statt einen zweiten Fall anzulegen."""
    from nc.db.conn import tx
    from nc.migration import uploader
    with tx() as c:
        inc = c.execute("INSERT INTO incidents (opened_ts, status, title) VALUES (?, 'open', 'Uplink 93 %')",
                        (NOW - 900,)).lastrowid
        ev = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', 'warning', "
                       "'packet_loss', 'V1')", (NOW - 890,)).lastrowid
        c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev))
    switch_to_agent()
    uploader.run_once(BridgeTransport(server_db))
    with tx() as c:
        c.execute("UPDATE incidents SET title = 'Uplink 96 %' WHERE id = ?", (inc,))
        ev2 = c.execute("INSERT INTO events (ts, source, severity, category, message) VALUES (?, 'agent', 'warning', "
                        "'packet_loss', 'V2')", (NOW - 500,)).lastrowid
        c.execute("INSERT INTO incident_events (incident_id, event_id) VALUES (?, ?)", (inc, ev2))
    uploader.run_once(BridgeTransport(server_db))
    rows = server_rows(server_db, "SELECT id, title FROM incidents WHERE opened_ts = ?", (NOW - 900,))
    assert [r["title"] for r in rows] == ["Uplink 96 %"]
    n = server_rows(server_db, "SELECT COUNT(*) AS n FROM incident_events WHERE incident_id = ?", (rows[0]["id"],))[0]["n"]
    assert n == 2


def test_imported_recent_event_does_not_change_live_states(nc_db, server_db):
    """Ein Minuten altes übernommenes kritisches Ereignis färbt weder MQTT/Home Assistant
    noch die Ampel noch den Heimnetz-Zustand rot."""
    import time as _t

    from nc.api.dashboard import compute_health_summary
    from nc.bridge import home_health
    from nc.migration import importer
    from nc.notify import mqtt
    from nc.settings import store
    now = _t.time()
    with use(server_db):
        before = (mqtt.build_state(store.get_all(mask_secrets=False), now)["status"],
                  home_health.compute(now)["level"])
        importer.import_batch(SRC, "Buero", "events", [
            {"_rowid": 1, "ts": now - 60, "source": "agent", "severity": "critical", "category": "packet_loss",
             "device_name": "Buero", "message": "Paketverlust 80 %"}])
        st = mqtt.build_state(store.get_all(mask_secrets=False), now)
        assert st["status"] == before[0] == "ok" and st["problem"] is False
        assert "Paketverlust 80 %" not in compute_health_summary()["reasons"]
        hh = home_health.compute(now)
        assert hh["level"] == before[1] and "Paketverlust 80 %" not in " ".join(hh["reasons"])


def test_dedupe_lookups_use_an_index(nc_db, server_db):
    """Jeder Schlüssel-Abgleich des Importers findet einen Index (kein Durchsuchen der Tabelle)."""
    from nc.migration import importer
    from nc.migration.tables import TABLES
    for spec in TABLES:
        if spec.mode == "merge":
            continue
        row = {k: 1 for k in spec.key}
        where, params = importer._where_key(spec, row)
        plan = " ".join(str(tuple(r)) for r in server_db.execute(
            f"EXPLAIN QUERY PLAN SELECT 1 FROM {spec.name} WHERE {where} LIMIT 1", params))
        assert "USING" in plan and "INDEX" in plan, (spec.name, plan)
    plan = " ".join(str(tuple(r)) for r in server_db.execute(
        "EXPLAIN QUERY PLAN SELECT 1 FROM measurements WHERE device_name = 'a' AND target_label = 'b' AND ts = 1"))
    assert "idx_measurements_key" in plan


def test_imported_wan_sample_does_not_replace_bridge_status(nc_db, server_db):
    import time as _t

    from nc.bridge import context
    from nc.migration import importer
    now = _t.time()
    server_db.execute("INSERT INTO wan_context (ts, source, up) VALUES (?, 'unifi_gateway', 1)", (now - 20,))
    server_db.commit()
    with use(server_db):
        # Server hatte noch nie Speed-Monitor-Werte: Lückenfüller-Grenze offen, die Zeile käme an
        importer.import_batch(SRC, "Buero", "wan_context", [
            {"_rowid": 1, "ts": now - 30, "source": "speed_monitor", "up": 0}])
        assert server_rows(server_db, "SELECT COUNT(*) AS n FROM wan_context WHERE source = 'speed_monitor'")[0]["n"] == 1
        cur = context.current(now)
    assert cur["source"] == "unifi_gateway" and cur["up"] is True
