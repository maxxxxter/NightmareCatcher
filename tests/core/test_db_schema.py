"""Migrationen und Repos des 2.0-Datenmodells."""
import sqlite3
import time


def _v14_db(path):
    """Datenbank im Stand v1.4 (user_version 0, ohne neue Tabellen/Spalten)."""
    from nc.db.schema import V1_SCHEMA
    conn = sqlite3.connect(path)
    conn.executescript(V1_SCHEMA)
    conn.execute("INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count, "
                 "received_count, loss_percent) VALUES (1, 'PC', 'EG', 'GW', '1.1.1.1', 8, 8, 0)")
    conn.execute("INSERT INTO speedtest_history (ts, down_mbps, up_mbps, latency_ms) VALUES (?, 500, 50, 9)",
                 (time.time(),))
    conn.execute("INSERT INTO settings (key, value) VALUES ('mail_to', '\"x@example.org\"')")
    conn.commit()
    conn.close()


def test_v14_database_is_migrated_to_latest(tmp_path):
    from nc import db
    from nc.db import repo_measurements, repo_settings
    from nc.db.schema import LATEST_VERSION, current_version
    path = tmp_path / "v14.db"
    _v14_db(path)
    db.init(str(path))
    conn = db.connection()
    assert current_version(conn) == LATEST_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("incidents", "incident_events", "clients", "client_samples", "traceroutes", "agent_commands",
              "wan_context", "topology_links", "notify_log", "lan_throughput", "lan_throughput_5m"):
        assert t in tables, t
    cols = {r[1] for r in conn.execute("PRAGMA table_info(measurements)")}
    assert {"rssi_dbm", "band", "bssid", "tx_rate_mbps"} <= cols
    # Bestandsdaten bleiben erhalten
    assert repo_measurements.devices() == ["PC"]
    # Alttabelle speedtest_history bleibt stehen (keine destruktive Migration)
    assert conn.execute("SELECT down_mbps FROM speedtest_history").fetchone()[0] == 500
    assert repo_settings.get("mail_to") == "x@example.org"
    db.close()


def test_migration_is_idempotent(tmp_path):
    from nc import db
    from nc.db.schema import LATEST_VERSION, current_version
    path = str(tmp_path / "x.db")
    db.init(path)
    db.init(path)
    assert current_version(db.connection()) == LATEST_VERSION
    db.close()


def test_incidents_repo_roundtrip(nc_db):
    from nc.core.events import emit
    from nc.db import repo_incidents
    e1 = emit("unifi", "warning", "wifi_congestion", "AP 1.OG Kanal 6 zu 78 %")
    e2 = emit("agent", "warning", "jitter", "Jitter hoch", device_name="Notebook")
    inc = repo_incidents.open_incident("AP 1.OG überlastet", cause_rule="wifi_congestion_ap", confidence=0.8,
                                       scope={"floor": "1.OG", "devices": ["Notebook"]})
    repo_incidents.attach_events(inc, [e1, e2, e2])
    assert repo_incidents.event_ids(inc) == [e1, e2]
    assert repo_incidents.incident_for_event(e2) == inc
    assert [i["id"] for i in repo_incidents.list_open()] == [inc]
    assert repo_incidents.event_counts([inc]) == {inc: 2}
    repo_incidents.update(inc, confidence=0.9)
    repo_incidents.close(inc)
    got = repo_incidents.get(inc)
    assert got["status"] == "closed" and got["confidence"] == 0.9 and got["scope"]["floor"] == "1.OG"
    assert repo_incidents.list_open() == []


def test_clients_repo(nc_db):
    from nc.db import repo_clients
    assert repo_clients.upsert("aa:bb", 100.0, name="TV-Box", is_wired=False, ap_mac="ap1") is True
    assert repo_clients.upsert("aa:bb", 200.0, ap_mac="ap2") is False
    c = repo_clients.get("aa:bb")
    assert c["name"] == "TV-Box" and c["ap_mac"] == "ap2" and c["first_seen"] == 100.0 and c["last_seen"] == 200.0
    assert c["is_wired"] is False and c["is_known"] is False
    repo_clients.insert_sample("aa:bb", "unifi", ts=150.0, rssi=-67, band="5")
    assert repo_clients.samples("aa:bb", 0)[0]["rssi"] == -67
    repo_clients.set_known("aa:bb")
    assert repo_clients.list_all()[0]["is_known"] is True


def test_agent_commands_pick_once_and_complete(nc_db):
    from nc.db import repo_agent_commands
    cid = repo_agent_commands.create("PC", "traceroute", {"target": "1.1.1.1"})
    picked = repo_agent_commands.pick_pending("PC")
    assert [c["id"] for c in picked] == [cid] and picked[0]["payload"]["target"] == "1.1.1.1"
    assert repo_agent_commands.pick_pending("PC") == []
    assert repo_agent_commands.complete(cid, "anderer-PC", {}) is False
    assert repo_agent_commands.complete(cid, "PC", {"ok": True}) is True
    assert repo_agent_commands.get(cid)["result"] == {"ok": True}


def test_wan_context_and_topology(nc_db):
    from nc.db import repo_topology, repo_wan_context
    repo_wan_context.insert("unifi_gateway", ts=10, up=True, latency_ms=12.0)
    repo_wan_context.insert("speed_monitor", ts=20, down_bps=5e8)
    assert repo_wan_context.latest()["source"] == "speed_monitor"
    assert repo_wan_context.latest("unifi_gateway")["up"] is True
    repo_topology.upsert("sw1", "gw", 3, ts=1)
    repo_topology.upsert("sw1", "gw", 4, ts=2)
    assert repo_topology.all_links() == [{"child_mac": "sw1", "parent_mac": "gw", "port": 4, "ts": 2}]


def test_lan_throughput_compaction_and_range(nc_db):
    from nc.db import repo_lan_throughput as lt
    base = 1_000_200.0  # Bucket-Grenze bei 1_000_200 (Vielfaches von 300)
    for i in range(10):  # 10 Werte im Abstand von 60 s -> 2 abgeschlossene Buckets
        lt.insert([{"device_mac": "sw1", "port_idx": None, "rx_bps": 1e6 * (i + 1), "tx_bps": 1e5, "link_mbps": 1000},
                   {"device_mac": "sw1", "port_idx": 3, "rx_bps": 2e6, "tx_bps": 2e6, "link_mbps": 100}],
                  ts=base + i * 60)
    latest = {(r["device_mac"], r["port_idx"]): r for r in lt.latest()}
    assert latest[("sw1", None)]["rx_bps"] == 1e7
    assert len(lt.latest(uplinks_only=True)) == 1
    assert lt.compact(now=base + 700) == 4          # 2 Buckets x 2 Ports
    assert lt.compact(now=base + 700) == 0          # nichts doppelt
    from nc.db.conn import query
    rows = query("SELECT * FROM lan_throughput_5m WHERE port_idx IS NULL ORDER BY ts")
    assert rows[0]["rx_avg_bps"] == 3e6 and rows[0]["rx_max_bps"] == 5e6
    hist = lt.query_range("sw1", None, base - 10, base + 600, max_points=3)
    assert 1 <= len(hist) <= 3
    assert lt.utilization_pct(5e8, 1e6, 1000) == 50.0
    assert lt.utilization_pct(5e8, 1e6, None) is None
    # Rohdaten weg -> Verlauf kommt aus der Verdichtung
    lt.prune(raw_before_ts=base + 10_000, compact_before_ts=0, now=base + 700)
    assert len(lt.query_range("sw1", None, base - 10, base + 600)) == 2


def test_retention_prune_runs(nc_db):
    from nc.core.events import emit
    from nc.db import repo_events, retention
    emit("server", "warning", "ping_latency", "alt", ts=1.0)
    emit("server", "warning", "ping_latency", "neu")
    retention.prune()
    assert [e["message"] for e in repo_events.since(0)] == ["neu"]
