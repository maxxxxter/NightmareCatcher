"""Migration v1.4 → 2.0 mit echtem Altbestand und alter Agent gegen den neuen Server.

1. Mit dem Code von v1.4 (v1.4.0, Commit c6131b2, per ``git archive``) eine echte Datenbank
   erzeugen (``make_v14_db.py``: alter Server-Prozess, alte API, simulierter Controller).
2. Neuen Server auf genau dieser Datei starten: startet, Schema migriert, Messwerte,
   Ereignisse, Einstellungen (inkl. UniFi-Zugang, Mail, Admin-Passwort), Etagen und
   Speedtest-Altdaten sind übernommen; die Oberfläche lädt.
3. v1.4-Agent (``agent/agent.py`` aus v1.4.0, unverändert) meldet sich beim neuen
   Server; seine Daten erscheinen in ``/api/v2/clients``, ``/api/v2/overview``,
   ``/api/v2/latency/distribution``.
"""
from __future__ import annotations

import sqlite3
from urllib.parse import quote

import httpx
import pytest

from .conftest import Api, agent_config, free_port, start_agent, start_new_server, wait_until, write_ping_file
from .fakes import unifi_controller as uc
from .make_v14_db import ADMIN_PASSWORD, V14_SETTINGS, build_v14_db

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def migrated(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("migration")
    db_path = tmp / "netdiag.db"
    expected = build_v14_db(db_path, tmp / "v14-work")
    con = sqlite3.connect(db_path)
    before = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("measurements", "events", "settings", "device_floor_map", "unifi_devices",
                        "speedtest_history", "ping_history")}
    assert con.execute("PRAGMA user_version").fetchone()[0] == 0
    con.close()
    logs = tmp / "logs"
    logs.mkdir()
    write_ping_file(tmp, {"192.168.1.1": {"rtt": 0.8}, "1.1.1.1": {"rtt": 12.0}, "192.168.1.60": {"rtt": 2.0}})
    port = free_port()
    server = start_new_server(tmp, db_path, port, logs, name="server-2.0-auf-v14-db")
    api = Api(f"http://127.0.0.1:{port}", db_path)
    try:
        yield {"tmp": tmp, "db": db_path, "api": api, "expected": expected, "before": before, "server": server,
               "logs": logs, "url": f"http://127.0.0.1:{port}"}
    finally:
        api.close()
        server.stop()


def test_v14_db_ist_echt(migrated):
    b = migrated["before"]
    assert b["measurements"] == migrated["expected"]["measurements_posted"] == 12
    assert b["events"] >= 2 and b["unifi_devices"] == 5 and b["speedtest_history"] == 2
    assert b["settings"] > 20


def test_schema_migriert_und_nichts_verloren(migrated):
    con = sqlite3.connect(migrated["db"])
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] >= 2
        for t, n in migrated["before"].items():
            if t in ("ping_history",):
                continue        # wächst weiter (Dauerping läuft)
            now = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            assert now >= n, f"{t}: vorher {n}, nachher {now}"
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"incidents", "clients", "traceroutes", "agent_commands", "lan_throughput"} <= tables
    finally:
        con.close()


def test_messwerte_und_ereignisse_uebernommen(migrated):
    api, exp = migrated["api"], migrated["expected"]
    for r in exp["status"]:     # letzter Stand je Agent und Ziel aus v1.4
        d = api.json(f"/api/v2/latency/distribution?device={r['device_name']}&target={r['target_label']}&range=7d")
        assert d["count"] == 6, (r, d)
    hist = api.json("/api/v2/events?range=7d&limit=2000")
    ids = {e["id"] for e in hist}
    assert {e["id"] for e in exp["events"]} <= ids
    marker = [e for e in hist if e["category"] == "user_marker"]
    assert any("Alter Marker" in e["message"] for e in marker)
    loss = next(e for e in hist if e["category"] == "packet_loss" and e["device_name"] == "PC-Alt")
    assert loss["severity"] == "critical" and loss["detail"]["loss_percent"] == 25.0
    dist = api.json("/api/v2/latency/distribution?device=PC-Alt&target=Internet-1&range=7d")
    assert dist["count"] == 6
    heat = api.json("/api/v2/patterns?range=7d")["heatmap"]
    assert heat["total"] >= 1
    # Speedtest-Altdaten: Endpunkt seit b9d3b90 entfernt, Tabelle bleibt (siehe test_schema_migriert…)
    assert api.get("/api/speedtest?days=7").status_code in (404, 410)


def test_einstellungen_uebernommen(migrated):
    api = migrated["api"]
    s = api.json("/api/v2/admin/settings")
    for key in ("unifi_username", "unifi_site", "mail_smtp_host", "mail_smtp_port", "mail_username", "mail_from",
                "mail_to", "mail_report_interval_hours", "mail_instant_alerts", "loss_percent_warn",
                "jitter_ms_warn", "event_cooldown_seconds", "monitor_wifi", "ping_target_local"):
        assert s[key] == V14_SETTINGS[key], key
    assert s["watch_targets"] == V14_SETTINGS["watch_targets"]
    assert s["unifi_password"] is True and s["mail_password"] is True     # Geheimnisse vorhanden
    assert s["unifi_controller_url"].startswith("http://127.0.0.1:")
    # Bestands-DB = bisher Heimnetz-Server: Server-Modul bleibt an (P11)
    assert s["server_module_enabled"] is True
    # Klartext über den Export (P11: nur mit ausdrücklicher Bestätigung)
    r = api.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": True})
    assert r.status_code == 200, r.text
    exp = r.json()
    plain = exp["nightmarecatcher_settings"]
    assert plain["unifi_password"] == uc.PASSWORD and plain["mail_password"] == "Mail-Geheim-14"
    assert "wan_max_mbps" not in plain and "speedtest_interval_hours" not in plain   # entfernt in 2.0
    assert exp["floor_map"][uc.GW] == {"floor": "Keller", "source": "manual"}
    assert exp["floor_map"][uc.SW_OG]["floor"] == "1.OG"


def test_admin_passwort_gilt_weiter(migrated):
    url = migrated["url"]
    remote = {"X-Forwarded-For": "192.168.1.77"}   # gilt als „nicht lokal“
    st = httpx.get(f"{url}/api/v2/admin/status", trust_env=False).json()
    assert st["password_set"] is True
    r = httpx.get(f"{url}/api/v2/admin/settings", headers=remote, trust_env=False)
    assert r.status_code == 401
    r = httpx.get(f"{url}/api/v2/admin/settings",
                  headers={**remote, "X-Admin-Password": quote(ADMIN_PASSWORD)}, trust_env=False)
    assert r.status_code == 200, r.text


def test_unifi_geraete_und_oberflaeche(migrated):
    api = migrated["api"]
    devs = {d["device_name"]: d for d in api.json("/api/v2/unifi/devices")}
    assert set(devs) == {"UDM Pro", "Switch EG", "Switch 1.OG", "AP EG", "AP 1.OG"}
    assert devs["UDM Pro"]["floor"] == "Keller" and devs["UDM Pro"]["floor_source"] == "manual"
    assert devs["AP 1.OG"]["floor"] == "1.OG"
    r = api.get("/")
    assert r.status_code == 200 and "NightmareCatcher" in r.text
    for asset in ("/static/js/app.js", "/static/css/tokens.css"):
        assert api.get(asset).status_code == 200, asset
    ov = api.json("/api/v2/overview")
    assert [a["area"] for a in ov["areas"]] == ["agents", "lan", "wlan", "gateway", "internet"]
    assert "Traceback" not in migrated["server"].log(), migrated["server"].log()[-3000:]


def test_alter_agent_v14_meldet_an_neuen_server(migrated):
    """Unveränderter v1.4-Agent (v1.4.0, Commit c6131b2) im CLI-Betrieb gegen den neuen Server."""
    tmp, api = migrated["tmp"], migrated["api"]
    old_agent = tmp / "v14-work" / "v14" / "agent"
    assert (old_agent / "agent.py").exists()
    cfg = agent_config(tmp / "v14-agent.yaml", name="PC-Alt-Agent", floor="2.OG", server_url=migrated["url"],
                       gateway="192.168.1.1", internet=["1.1.1.1", "192.0.2.55"], interval=3)
    proc = start_agent(tmp, migrated["logs"], cfg, "agent-v14", agent_dir=old_agent, wrapper=False)
    try:
        def dist(target):
            return api.json(f"/api/v2/latency/distribution?device=PC-Alt-Agent&target={target}&range=1h")
        wait_until(lambda: dist("Gateway")["count"] >= 1, 30, what="Report des v1.4-Agenten", show=proc.log)
        gw, i1, i2 = dist("Gateway"), dist("Internet-1"), dist("Internet-2")
        assert gw["loss_percent"] == 0 and gw["p50_ms"] is not None
        assert i1["count"] >= 1 and i1["loss_percent"] == 0
        assert i2["loss_percent"] == 100                          # 192.0.2.55 unerreichbar
        # Ereignis des alten Agenten (100 % Verlust) inkl. alter Traceroute im detail
        ev = wait_until(lambda: [e for e in api.json("/api/v2/events?range=1h&device=PC-Alt-Agent")
                                 if e["category"] == "packet_loss"], 20, what="Ereignis des v1.4-Agenten")[0]
        assert ev["source"] == "agent" and ev["severity"] == "critical"
        ov = api.json("/api/v2/overview")
        agents = next(a for a in ov["areas"] if a["area"] == "agents")
        assert agents["level"] in ("warning", "critical"), agents
        ev_floor = ev["floor"]
        assert ev_floor == "2.OG"
        # Befehlskanal: v1.4-Agent kennt keine Aufträge, Report-Antwort darf sie trotzdem enthalten
        api.post("/api/v2/agent/commands", json={"device_name": "PC-Alt-Agent", "kind": "measure_now",
                                                 "payload": {}})
        n = dist("Gateway")["count"]
        wait_until(lambda: dist("Gateway")["count"] > n, 15, what="weitere Reports trotz Auftrag")
        assert proc.alive(), proc.log()[-3000:]
        assert "Traceback" not in proc.log(), proc.log()[-3000:]
    finally:
        proc.stop()
