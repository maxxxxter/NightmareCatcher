"""P13: Kopplung per Code, eigene Agent-Tokens, Vorgaben für Agenten, mDNS."""
import asyncio

import pytest

REPORT = {"device_name": "Notebook", "floor": "OG", "ts": 0, "measurements": [], "events": []}


@pytest.fixture(autouse=True)
def _reset_pairing(nc_db):
    from nc.core import pairing
    pairing.reset()
    yield
    pairing.reset()


def _code(local):
    r = local.post("/api/v2/admin/pairing/code")
    assert r.status_code == 200, r.text
    code = r.json()["pairing"]["code"]
    assert code and len(code) == 6 and code.isdigit()
    return code


def _claim(remote, code, name="Notebook", device_id="nc1-aaaa"):
    return remote.post("/api/v2/pairing/claim", json={"code": code, "device_name": name, "device_id": device_id,
                                                     "floor": "OG", "agent_version": "2.1.0"})


def test_pair_and_report_with_own_token(clients):
    remote, local = clients
    # Vor der Kopplung: Empfang offen (abwärtskompatibel)
    assert remote.post("/api/report", json=REPORT).status_code == 200
    assert remote.get("/api/v2/pairing/info").json()["pairing_open"] is False
    code = _code(local)
    info = remote.get("/api/v2/pairing/info").json()
    assert info["app"] == "NightmareCatcher" and info["pairing_open"] is True and info["pairing_api"] == 1
    r = _claim(remote, code)
    assert r.status_code == 200, r.text
    body = r.json()
    token = body["agent_token"]
    assert len(token) >= 32
    assert body["config"]["gateway"] and body["config"]["report_interval_seconds"] == 10
    # Code gilt nur einmal
    assert _claim(remote, code, device_id="nc1-bbbb").status_code == 410
    # Ab jetzt nur noch mit Token
    assert remote.post("/api/report", json=REPORT).status_code == 401
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": token}).status_code == 200
    assert remote.post("/api/report", json=REPORT, headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert remote.get("/api/v2/agent/config", headers={"X-Agent-Token": token}).status_code == 200
    state = local.get("/api/v2/admin/pairing").json()
    assert [a["device_name"] for a in state["agents"]] == ["Notebook"]
    assert state["open_without_token"] is False
    assert "token_hash" not in state["agents"][0]


def test_token_is_stored_hashed_only(clients):
    remote, local = clients
    token = _claim(remote, _code(local)).json()["agent_token"]
    from nc.db import repo_settings
    raw = str(repo_settings.get("paired_agents"))
    assert token not in raw


def test_shared_token_still_works(clients):
    from nc.settings import store
    remote, local = clients
    store.update({"agent_token": "gemeinsam"})
    token = _claim(remote, _code(local)).json()["agent_token"]
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": "gemeinsam"}).status_code == 200
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": token}).status_code == 200
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": "falsch"}).status_code == 401


def test_remove_agent_revokes_token(clients):
    remote, local = clients
    body = _claim(remote, _code(local)).json()
    token, agent_id = body["agent_token"], body["agent_id"]
    assert local.delete(f"/api/v2/admin/pairing/agents/{agent_id}").status_code == 200
    # Kein Agent mehr gekoppelt und kein gemeinsames Token: wieder offen, das alte Token stört nicht.
    from nc.core import pairing
    assert not pairing.has_agents()
    assert local.delete(f"/api/v2/admin/pairing/agents/{agent_id}").status_code == 404
    # Mit einem zweiten gekoppelten Agenten gilt das entfernte Token nicht mehr.
    _claim(remote, _code(local), name="Zweiter", device_id="nc1-cccc")
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": token}).status_code == 401


def test_repair_same_device_replaces_entry(clients):
    remote, local = clients
    old = _claim(remote, _code(local)).json()["agent_token"]
    new = _claim(remote, _code(local)).json()["agent_token"]
    from nc.core import pairing
    assert len(pairing.list_agents()) == 1
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": new}).status_code == 200
    from nc.core import auth
    auth.reset_rate_limit()
    assert remote.post("/api/report", json=REPORT, headers={"X-Agent-Token": old}).status_code == 401


def test_wrong_codes_exhaust_code(clients, nc_app):
    from fastapi.testclient import TestClient
    remote, local = clients
    code = _code(local)
    wrong = "000000" if code != "000000" else "111111"
    statuses = []
    for i in range(5):   # verschiedene Adressen, damit nur der Code-Zähler greift
        c = TestClient(nc_app, client=(f"192.168.1.{60 + i}", 50000))
        statuses.append(_claim(c, wrong).status_code)
    assert statuses[:4] == [401] * 4 and statuses[4] == 410
    # Auch der richtige Code gilt jetzt nicht mehr
    c = TestClient(nc_app, client=("192.168.1.99", 50000))
    r = _claim(c, code)
    assert r.status_code == 410 and r.json()["detail"]["code"] == "pairing_exhausted"
    assert local.get("/api/v2/admin/pairing").json()["pairing"]["code"] is None


def test_per_address_rate_limit(clients):
    remote, local = clients
    from nc.core import pairing
    for _ in range(5):
        pairing.new_code()
        _claim(remote, "12345")          # zu kurz: falsch
    pairing.new_code()
    assert _claim(remote, "123456").status_code == 429


def test_code_expires(clients, monkeypatch):
    remote, local = clients
    from nc.core import pairing
    code = _code(local)
    real = pairing.time.time
    monkeypatch.setattr(pairing.time, "time", lambda: real() + pairing.CODE_TTL_SECONDS + 1)
    r = _claim(remote, code)
    assert r.status_code == 410 and r.json()["detail"]["code"] == "pairing_expired"


def test_code_with_spaces_accepted(clients):
    remote, local = clients
    code = _code(local)
    assert _claim(remote, f"{code[:3]} {code[3:]}").status_code == 200


def test_admin_endpoints_protected(clients):
    remote, local = clients
    assert remote.post("/api/v2/admin/pairing/code").status_code == 403
    assert remote.get("/api/v2/admin/pairing").status_code == 403


def test_stage_local_blocks_pairing(clients, stage_local):
    remote, local = clients
    assert local.post("/api/v2/admin/pairing/code").status_code == 409
    assert local.get("/api/v2/pairing/info").status_code == 409
    assert local.post("/api/v2/pairing/claim", json={"code": "123456", "device_name": "x"}).status_code == 409
    assert remote.get("/api/v2/pairing/info").status_code == 403    # andere Geräte: gar nicht erreichbar
    # Der Zustand ist lesbar (Einstellungsseite zeigt dann den Hinweis)
    assert local.get("/api/v2/admin/pairing").json()["stage"] == "local"


def test_agent_config_follows_server_settings(clients):
    from nc.settings import store
    remote, local = clients
    store.update({"ping_target_local": "192.168.5.1", "ping_target_internet": "9.9.9.9",
                  "loss_percent_warn": 2.5, "jitter_ms_warn": 15.0, "traceroute_auto": False,
                  "agent_report_interval_seconds": 30, "agent_ping_count": 5})
    cfg = _claim(remote, _code(local)).json()["config"]
    assert cfg == {"report_interval_seconds": 30, "ping_count": 5, "gateway": "192.168.5.1",
                   "internet": ["9.9.9.9"], "loss_percent_trigger": 2.5, "jitter_ms_trigger": 15.0,
                   "traceroute_on_anomaly": False}


def test_server_urls():
    from nc.core import pairing
    assert pairing.server_urls(None) == []
    assert pairing.server_urls(("127.0.0.1", 8765)) == []
    assert pairing.server_urls(("192.168.1.78", 8765)) == ["http://192.168.1.78:8765"]


# --- mDNS ----------------------------------------------------------------------

class _FakeZC:
    def __init__(self):
        self.registered = []
        self.closed = False

    async def async_register_service(self, info, allow_name_change=False):
        self.registered.append(info)

    async def async_unregister_service(self, info):
        self.registered.remove(info)

    async def async_close(self):
        self.closed = True


def test_mdns_wanted_only_in_stage_server_with_lan_bind(nc_db):
    from nc.collectors import mdns
    from nc.core import capabilities
    from nc.settings import store
    capabilities.set_current_bind("127.0.0.1", 8765)
    assert mdns.wanted() is None
    capabilities.set_current_bind("192.168.1.78", 8765)
    name, port, addrs = mdns.wanted()
    assert port == 8765 and addrs == ["192.168.1.78"]
    store.update({"agent_mdns_enabled": False})
    assert mdns.wanted() is None
    store.update({"agent_mdns_enabled": True, "server_module_enabled": False})
    assert mdns.wanted() is None
    capabilities.set_current_bind(None)


def test_mdns_announcer_registers_and_withdraws(nc_db):
    pytest.importorskip("zeroconf")
    from nc.collectors import mdns
    made = []

    def factory():
        made.append(_FakeZC())
        return made[-1]

    a = mdns.Announcer(factory)

    async def run():
        await a.sync(("PC", 8765, ["192.168.1.78"]))
        assert len(made) == 1 and len(made[0].registered) == 1
        info = made[0].registered[0]
        assert info.type == mdns.SERVICE_TYPE and info.port == 8765
        assert info.properties[b"app"] == b"NightmareCatcher"
        await a.sync(("PC", 8765, ["192.168.1.78"]))     # unverändert: nichts Neues
        assert len(made) == 1
        await a.sync(None)
        assert made[0].registered == [] and made[0].closed
        assert mdns.status()["active"] is False

    asyncio.run(run())


def test_last_seen_persisted_with_frequent_reports(clients):
    """Meldungen alle 10 s: last_seen wird trotzdem etwa minütlich gespeichert (Codex-Review)."""
    from nc.core import pairing
    from nc.db import repo_settings
    remote, local = clients
    body = _claim(remote, _code(local)).json()
    t0 = repo_settings.get("paired_agents")[0]["last_seen"]
    for i in range(1, 13):                       # 2 Minuten im 10-s-Takt
        assert pairing.verify_token(body["agent_token"], now=t0 + 10 * i) == body["agent_id"]
    stored = repo_settings.get("paired_agents")[0]["last_seen"]
    assert stored >= t0 + 60


def test_mdns_service_name_valid_for_zeroconf():
    """zeroconf prüft streng (Dienstname höchstens 15 Zeichen); Agent sucht denselben Typ."""
    pytest.importorskip("zeroconf")
    import sys
    from pathlib import Path

    from zeroconf._utils.name import service_type_name

    from nc.collectors import mdns
    info = mdns._service_info("SERVER-PC mit langem Namen", 8000, ["192.168.1.78"])
    assert service_type_name(info.name, strict=True) == mdns.SERVICE_TYPE
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
    import pairing as agent_pairing
    assert agent_pairing.SERVICE_TYPE == mdns.SERVICE_TYPE
