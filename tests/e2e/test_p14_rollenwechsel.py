"""P14: Rollenwechsel mit zwei echten Prozessen.

PC A misst bisher allein (Stufe 1). PC B wird Heimnetz-Server (Server-Modul an,
Agent-Token). A übergibt an B: A prüft die Verbindung, wechselt zum Agenten, lädt
seine Historie hoch; danach ruht A's UniFi-Abfrage (Regel 1), A's Messung läuft
weiter und meldet an B. Zurück zur eigenen Auswertung läuft alles wieder an. Nichts geht ins Netz (Attrappen,
siehe conftest).
"""
from __future__ import annotations

import sqlite3
import time

import pytest

from .conftest import Api, free_port, start_new_server, wait_until, write_ping_file

pytestmark = pytest.mark.e2e

TOKEN = "p14-agent-token"


def _seed_history(db_path, n=30):
    con = sqlite3.connect(str(db_path), timeout=10)
    try:
        now = time.time()
        for i in range(n):
            con.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                           received_count, loss_percent, avg_latency_ms) VALUES (?, 'Alt-PC', 'EG', 'Gateway',
                           '192.168.1.1', 8, 8, 0, 2.0)""", (now - 86400 + i * 60,))
        con.execute("""INSERT INTO events (ts, source, severity, category, device_name, floor, message)
                       VALUES (?, 'agent', 'warning', 'packet_loss', 'Alt-PC', 'EG', 'Altes Ereignis')""", (now - 3600,))
        con.execute("INSERT INTO lan_throughput (ts, device_mac, rx_bps, tx_bps, link_mbps) "
                    "VALUES (?, 'f0:00:00:00:00:09', 1e6, 1e6, 1000)", (now - 7200,))
        con.commit()
    finally:
        con.close()


def _loops(api):
    return {r["name"]: r for r in api.json("/api/v2/admin/loops")}


def test_rollenwechsel_lokal_zu_agent(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    write_ping_file(tmp_path, {"192.168.1.1": {"rtt": 0.8}, "1.1.1.1": {"rtt": 12.0}})
    a_db, b_db = tmp_path / "a.db", tmp_path / "b.db"
    a_port, b_port = free_port(), free_port()
    a = start_new_server(tmp_path, a_db, a_port, logs, name="pc-a-lokal")
    b = start_new_server(tmp_path, b_db, b_port, logs, name="pc-b-server")
    api_a, api_b = Api(f"http://127.0.0.1:{a_port}", a_db), Api(f"http://127.0.0.1:{b_port}", b_db)
    b_url = f"http://127.0.0.1:{b_port}"
    try:
        assert api_a.json("/api/v2/role")["role"] == "standalone"
        assert api_a.json("/api/v2/meta/capabilities")["stage"] == "local"
        _seed_history(a_db)
        r = api_a.put("/api/v2/admin/settings", json={"local_device_name": "PC-A"})
        assert r.status_code == 200, r.text

        # B wird Heimnetz-Server mit Agent-Token
        # (B misst sich hier nicht selbst: beide Prozesse laufen auf derselben Maschine und
        # hätten dieselbe feste Geräte-ID, B würde A's Meldungen sonst als doppelt ablehnen.)
        r = api_b.put("/api/v2/admin/settings", json={"server_module_enabled": True, "agent_token": TOKEN,
                                                      "local_measure_enabled": False})
        assert r.status_code == 200, r.text
        wait_until(lambda: api_b.json("/api/v2/meta/capabilities")["stage"] == "server", 20, what="B in Stufe 2")

        # A prüft: falsches Token, dann richtiges
        bad = api_a.post("/api/v2/role/check", json={"server_url": b_url, "agent_token": "falsch"}).json()
        assert bad["ok"] is False and bad["token_ok"] is False
        ok = api_a.post("/api/v2/role/check", json={"server_url": b_url, "agent_token": TOKEN}).json()
        assert ok["ok"] is True, ok

        # Wechsel: A wird Agent von B, Historie wandert
        switched = time.time()
        r = api_a.post("/api/v2/role/agent", json={"server_url": b_url, "agent_token": TOKEN})
        assert r.status_code == 200 and r.json()["role"] == "agent", r.text
        st = wait_until(lambda: (lambda s: s if s["upload"]["state"] == "done" else None)(api_a.json("/api/v2/role")),
                        40, what="Hochladen fertig", show=lambda: api_a.json("/api/v2/role"))
        assert st["upload"]["progress"]["measurements"]["remaining"] == 0

        con = sqlite3.connect(str(b_db), timeout=10)
        try:
            n_meas = con.execute("SELECT COUNT(*) FROM measurements WHERE device_name = 'Alt-PC'").fetchone()[0]
            n_ev = con.execute("SELECT COUNT(*) FROM events WHERE message = 'Altes Ereignis'").fetchone()[0]
            n_lan = con.execute("SELECT COUNT(*) FROM lan_throughput WHERE device_mac = 'f0:00:00:00:00:09'").fetchone()[0]
        finally:
            con.close()
        assert (n_meas, n_ev, n_lan) == (30, 1, 1)
        imports = api_b.json("/api/v2/migration/imports")
        assert imports and imports[0]["finished_ts"]

        # Regel 1: A fragt UniFi nicht mehr ab; A's Messung läuft weiter
        loops = wait_until(lambda: (lambda lp: lp if lp["unifi_poll"]["paused"] else None)(_loops(api_a)),
                           15, what="Loops ruhen", show=lambda: _loops(api_a))
        assert not loops["history_upload"]["paused"] and not loops["prune"]["paused"]
        assert not loops["local_measure"]["paused"]
        assert api_a.json("/api/v2/role")["unifi_poller"] is False

        # ... und meldet jetzt an B (gleicher Gerätename), nicht mehr in die eigene DB
        def _b_live():
            c = sqlite3.connect(str(b_db), timeout=10)
            try:
                return c.execute("SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-A' AND ts > ?",
                                 (switched,)).fetchone()[0] or None
            finally:
                c.close()
        wait_until(_b_live, 40, what="Messung von A kommt bei B an",
                   show=lambda: api_a.json("/api/v2/local/status")["log"][-6:])
        con = sqlite3.connect(str(a_db), timeout=10)
        try:
            a_live = con.execute("SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-A' AND ts > ?",
                                 (time.time() - 5,)).fetchone()[0]
        finally:
            con.close()
        assert a_live == 0

        # A's eigene Daten sind noch da (kein Löschen)
        con = sqlite3.connect(str(a_db), timeout=10)
        try:
            assert con.execute("SELECT COUNT(*) FROM measurements WHERE device_name = 'Alt-PC'").fetchone()[0] == 30
        finally:
            con.close()

        # Zurück: A wertet wieder selbst aus
        r = api_a.post("/api/v2/role/standalone")
        assert r.status_code == 200 and r.json()["role"] == "standalone"
        wait_until(lambda: (lambda lp: not lp["unifi_poll"]["paused"] and lp["unifi_poll"]["running"])(_loops(api_a)),
                   15, what="Loops laufen wieder", show=lambda: _loops(api_a))
    finally:
        api_a.close()
        api_b.close()
        a.stop()
        b.stop()
