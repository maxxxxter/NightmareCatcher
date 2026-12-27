"""P17: Gesamtprobe 2.1 – wie die Pakete P11 bis P15 ineinandergreifen (echte Prozesse).

Ablauf an einem frischen Server S:
1. Erststart: Stufe 1 (nur 127.0.0.1), Assistent offen, API ohne Sitzung gesperrt (P11, P15).
2. Assistent wählt „Heimnetz-Server“ wie die Oberfläche (Passwort, Schalter, setup):
   S bindet ohne Neustart ins LAN, von außen nur mit Admin-Passwort (P11, P15).
3. Kopplung: S zeigt einen Code, ein echter Agent koppelt sich und meldet mit eigenem
   Token, ungekoppelte Meldungen werden abgelehnt (P13).
4. Rollenwechsel per Kopplungscode: PC A (Stufe 1, mit Historie) übergibt an S,
   ohne ein Token abzutippen; die Historie kommt an, A's Messung meldet weiter (P13+P14).
5. Agent entfernen: sein Token gilt nicht mehr (P13).
6. Schalter aus: S fällt auf 127.0.0.1 zurück und nimmt keine Agenten mehr an (P11).

Der Windows-Dienst (P16) läuft nur unter Windows und wird in der Windows-CI geprüft.
"""
from __future__ import annotations

import socket
import sqlite3
import time

import httpx
import pytest

from .conftest import (ROOT, Api, agent_config, free_port, start_agent, start_new_server, wait_until,
                       write_ping_file)

pytestmark = pytest.mark.e2e

PASSWORD = "p17-geheim-Passwort"


def _lan_ip() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.123", 9))  # verschickt nichts, wählt nur die Schnittstelle
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith("127.") else ip


def _zeroconf() -> bool:
    try:
        import zeroconf  # noqa: F401
        return True
    except ImportError:
        return False


def _count(db, sql, *args) -> int:
    con = sqlite3.connect(str(db), timeout=10)
    try:
        return con.execute(sql, args).fetchone()[0]
    finally:
        con.close()


def _seed_history(db_path, n=20):
    con = sqlite3.connect(str(db_path), timeout=10)
    try:
        now = time.time()
        for i in range(n):
            con.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                           received_count, loss_percent, avg_latency_ms) VALUES (?, 'A-Historie', 'OG', 'Gateway',
                           '192.168.1.1', 8, 8, 0, 3.0)""", (now - 7200 + i * 60,))
        con.commit()
    finally:
        con.close()


def _new_code(api: Api) -> str:
    r = api.post("/api/v2/admin/pairing/code")
    assert r.status_code == 200, r.text
    code = r.json()["pairing"]["code"]
    assert code and len(code) == 6
    return code


def test_zusammenspiel_21(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    write_ping_file(tmp_path, {"192.168.1.1": {"rtt": 0.9}, "1.1.1.1": {"rtt": 11.0}})
    s_db, a_db = tmp_path / "s.db", tmp_path / "a.db"
    s_port, a_port = free_port(), free_port()
    s = start_new_server(tmp_path, s_db, s_port, logs, name="p17-server", host="0.0.0.0")
    a = start_new_server(tmp_path, a_db, a_port, logs, name="p17-pc-a",
                         extra_env={"NC_SERVER_DISCOVERY_SECONDS": "5"})
    s_url = f"http://127.0.0.1:{s_port}"
    api_s, api_a = Api(s_url, s_db), Api(f"http://127.0.0.1:{a_port}", a_db)
    bare = httpx.Client(base_url=s_url, timeout=10, trust_env=False)
    bare_a = httpx.Client(base_url=f"http://127.0.0.1:{a_port}", timeout=10, trust_env=False)
    agent = None
    try:
        # 1. Erststart -------------------------------------------------------------
        caps = bare.get("/api/v2/meta/capabilities").json()
        assert caps["stage"] == "local" and caps["bind"]["host"] == "127.0.0.1"
        assert caps["setup"]["completed"] is False, "frische Installation zeigt den Assistenten"
        assert caps["features"]["agents"]["status"] == "unavailable"
        assert bare.get("/api/v2/admin/settings").status_code in (401, 403), "ohne Sitzung kein Zugriff"
        assert bare.get("/api/v2/pairing/info").status_code in (401, 403, 409), "Stufe 1 nimmt keine Agenten an"

        # 2. Assistent: Heimnetz-Server (Reihenfolge wie wizard.js) ------------------
        r = api_s.put("/api/v2/admin/settings", json={"ui_open_mode": "browser", "local_device_name": "S-PC"})
        assert r.status_code == 200, r.text
        r = api_s.put("/api/v2/admin/password", json={"password": PASSWORD})
        assert r.status_code == 200, r.text
        r = api_s.post("/api/v2/meta/setup", json={"completed": True, "choice": "server"})
        assert r.status_code == 200 and r.json()["completed"] is True, r.text
        r = api_s.put("/api/v2/admin/settings", json={"server_module_enabled": True,
                                                      # S misst sich nicht selbst (gleiche Geräte-ID wie A)
                                                      "local_measure_enabled": False})
        assert r.status_code == 200, r.text
        caps = wait_until(lambda: (lambda c: c if c["stage"] == "server" and c["bind"]["lan"] else None)(
            bare.get("/api/v2/meta/capabilities").json()), 20, what="S bindet ins LAN",
            show=lambda: bare.get("/api/v2/meta/capabilities").json())
        assert caps["setup"] == {**caps["setup"], "completed": True, "choice": "server"}
        assert caps["access"]["admin_password_set"] is True
        lan = _lan_ip()
        if lan:
            ext = httpx.Client(base_url=f"http://{lan}:{s_port}", timeout=10, trust_env=False)
            try:
                assert ext.get("/api/ping").status_code == 200, "S ist im LAN erreichbar"
                assert ext.get("/api/v2/admin/settings").status_code == 401, "von außen nur mit Passwort"
                ok = ext.get("/api/v2/admin/settings", headers={"X-Admin-Password": PASSWORD})
                assert ok.status_code == 200, ok.text
            finally:
                ext.close()

        # 3. Kopplung eines echten Agenten ----------------------------------------
        import sys
        sys.path.insert(0, str(ROOT / "agent"))
        try:
            import pairing as agent_pairing  # agent/pairing.py
        finally:
            sys.path.remove(str(ROOT / "agent"))
        code = _new_code(api_s)
        with httpx.Client(trust_env=False) as c:
            info = agent_pairing.server_info(c, s_url)
            assert info["pairing_open"] is True
            claimed = agent_pairing.claim(c, s_url, code, "Agent-Keller", device_id="e2e-agent-keller", floor="KG")
        token = claimed["agent_token"]
        assert claimed["config"]["gateway"], "Agent bekommt seine Vorgaben vom Server"
        cfg = agent_config(tmp_path / "agent.yaml", name="Agent-Keller", floor="KG", server_url=s_url,
                           gateway="192.168.1.1", internet=["1.1.1.1"])
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("agent_token: ''", f"agent_token: {token}"),
                       encoding="utf-8")
        assert token in cfg.read_text(encoding="utf-8")
        agent = start_agent(tmp_path, logs, cfg, "Agent-Keller")
        wait_until(lambda: _count(s_db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'Agent-Keller'"),
                   40, what="Meldung des gekoppelten Agenten", show=lambda: agent.log()[-1500:])
        state = api_s.json("/api/v2/admin/pairing")
        assert [x["device_name"] for x in state["agents"]] == ["Agent-Keller"]
        assert state["open_without_token"] is False
        assert bare.get("/api/v2/agent/config").status_code == 401, "ohne Token keine Vorgaben"
        assert bare.get("/api/v2/agent/config", headers={"X-Agent-Token": token}).status_code == 200

        # 4. Rollenwechsel von A per Kopplungscode -----------------------------------
        _seed_history(a_db)
        r = api_a.put("/api/v2/admin/settings", json={"local_device_name": "PC-A"})
        assert r.status_code == 200, r.text
        if _zeroconf():   # mDNS ist optional (CI ohne zeroconf: Adresse wird eingegeben)
            # Regel 1: A's Hintergrund-Suche meldet S als Hinweis, schaltet aber nicht um
            hint = wait_until(lambda: [e for e in bare_a.get("/api/v2/meta/capabilities").json()["network_servers"]
                                       if e["url"].endswith(f":{s_port}")], 30, what="Hinweis „Server gefunden“ an A")
            assert hint[0]["name"] and api_a.json("/api/v2/role")["role"] == "standalone"
            assert bare.get("/api/v2/meta/capabilities").json()["network_servers"] == [], "Server sucht nicht"
            found = wait_until(lambda: [e for e in api_a.json("/api/v2/role/discover")
                                        if e["url"].endswith(f":{s_port}")], 20, what="A findet S per mDNS")
            assert found[0]["version"]
        code = _new_code(api_s)
        chk = api_a.post("/api/v2/role/check", json={"server_url": s_url, "pairing_code": code}).json()
        assert chk["ok"] is True and chk["version"] == "v2.1.0", chk
        bad = api_a.post("/api/v2/role/agent", json={"server_url": s_url, "pairing_code": "000000"})
        assert bad.status_code == 409 and api_a.json("/api/v2/role")["role"] == "standalone", bad.text
        switched = time.time()
        r = api_a.post("/api/v2/role/agent", json={"server_url": s_url, "pairing_code": code})
        assert r.status_code == 200 and r.json()["role"] == "agent", r.text
        assert r.json()["upstream"]["token_set"] is True
        wait_until(lambda: api_a.json("/api/v2/role")["upload"]["state"] == "done", 40, what="Historie hochgeladen",
                   show=lambda: api_a.json("/api/v2/role"))
        assert _count(s_db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'A-Historie'") == 20
        assert sorted(x["device_name"] for x in api_s.json("/api/v2/admin/pairing")["agents"]) == \
            ["Agent-Keller", "PC-A"]
        wait_until(lambda: _count(s_db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-A' AND ts > ?",
                                  switched), 40, what="A meldet live an S",
                   show=lambda: api_a.json("/api/v2/local/status")["log"][-6:])
        assert api_a.json("/api/v2/role")["unifi_poller"] is False, "Regel 1: nur S fragt UniFi ab"
        assert bare_a.get("/api/v2/meta/capabilities").json()["network_servers"] == [], "als Agent kein Hinweis mehr"

        # 5. Agent entfernen -------------------------------------------------------
        keller = next(x for x in api_s.json("/api/v2/admin/pairing")["agents"] if x["device_name"] == "Agent-Keller")
        assert api_s.http.delete(f"/api/v2/admin/pairing/agents/{keller['id']}").status_code == 200
        assert bare.get("/api/v2/agent/config", headers={"X-Agent-Token": token}).status_code == 401

        # 6. Schalter aus ----------------------------------------------------------
        r = api_s.put("/api/v2/admin/settings", json={"server_module_enabled": False})
        assert r.status_code == 200, r.text
        wait_until(lambda: (lambda c: c["stage"] == "local" and c["bind"]["host"] == "127.0.0.1")(
            bare.get("/api/v2/meta/capabilities").json()), 20, what="S zurück auf 127.0.0.1")
        assert bare.get("/api/v2/pairing/info").status_code in (401, 403, 409)
        assert s.alive() and a.alive() and agent.alive()
    finally:
        bare.close()
        bare_a.close()
        api_s.close()
        api_a.close()
        for p in (agent, a, s):
            if p is not None:
                p.stop()
