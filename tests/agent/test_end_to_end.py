"""Agent gegen den echten Server aus B1 (FastAPI-TestClient statt Netzwerk):
Report mit WLAN-Werten, Auftrag anlegen, abholen, Traceroute melden, Token."""

import pytest

import agent as agent_mod
from agent import AgentCore, build_targets
from conftest import make_cfg
from test_agent_core import HOPS, WLAN, fake_ping, wait_for


@pytest.fixture()
def core_for(clients, monkeypatch):
    remote, local = clients
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"8.8.8.8": 4}))
    made = []

    def make(token=""):
        cfg = make_cfg(server_url="http://testserver", agent_token=token)
        cfg["anomaly"]["traceroute_on_anomaly"] = False
        core = AgentCore(cfg, build_targets(cfg), remote, trace_fn=lambda t: HOPS,
                         wlan_fn=lambda: WLAN, mac_fn=lambda: None)
        made.append(core)
        return core
    make.admin = local  # Aufträge von Hand anlegen: nur Admin
    yield make, remote
    for c in made:
        c.close()


def test_report_command_traceroute_roundtrip(core_for):
    make, remote = core_for
    core = make()
    core.cycle()
    assert core.status["server"] == "ok"

    from nc.db import repo_measurements
    status = repo_measurements.device_status(stale_after_seconds=600, loss_warn=5, loss_crit=20,
                                             jitter_warn=30, jitter_crit=60)
    row = next(r for r in status if r["target_label"] == "Gateway")
    assert row["rssi_dbm"] == -60 and row["band"] == "5" and row["bssid"] == "aa:bb:cc:dd:ee:01"
    assert row["tx_rate_mbps"] == 866.7

    cid = make.admin.post("/api/v2/agent/commands", json={
        "device_name": "PC-Test", "kind": "traceroute",
        "payload": {"target": "1.1.1.1", "trigger": "mark"}}).json()["id"]
    core.cycle()  # Auftrag kommt mit der Report-Antwort
    assert wait_for(lambda: (core.status.get("last_traceroute") or {}).get("id") is not None)

    traces = remote.get("/api/v2/traceroutes?device=PC-Test").json()
    assert len(traces) == 1
    tr = traces[0]
    assert tr["trigger"] == "command" and tr["target"] == "1.1.1.1"
    assert tr["hops"][1]["ip"] == "1.1.1.1" and tr["hops"][1]["rtt_ms"] == [12.0, None, 11.0]
    # Auftrag ist erledigt und wird nicht erneut ausgeliefert
    assert remote.get("/api/v2/agent/commands?device=PC-Test").json()["commands"] == []
    from nc.db import repo_agent_commands
    cmd = repo_agent_commands.get(cid)
    assert cmd["done_ts"] and cmd["result"] == {"traceroute_id": tr["id"]}


def test_measure_now_roundtrip(core_for):
    make, remote = core_for
    core = make()
    cid = make.admin.post("/api/v2/agent/commands",
                      json={"device_name": "PC-Test", "kind": "measure_now", "payload": {}}).json()["id"]
    core.cycle()
    assert core.wake.is_set()
    core.cycle()
    # Ergebnis wurde angenommen: Auftrag gilt als erledigt
    assert remote.get("/api/v2/agent/commands?device=PC-Test").json()["commands"] == []
    assert core._pending_measure == []
    from nc.db import repo_agent_commands
    cmd = repo_agent_commands.get(cid)
    assert cmd["done_ts"] and cmd["result"]["ok"] is True


def test_events_are_accepted_by_server(core_for):
    make, remote = core_for
    make().cycle()  # 8.8.8.8 mit 100 % Verlust -> Ereignis packet_loss
    items = remote.get("/api/v2/events").json()
    assert any(e.get("category") == "packet_loss" and e.get("source") == "agent" for e in items)


def test_agent_token_enforced(core_for):
    make, remote = core_for
    from nc.settings import store
    store.update({"agent_token": "s3cret"})
    wrong = make(token="falsch")
    wrong.cycle()
    assert wrong.status["server"] == "auth"
    right = make(token="s3cret")
    right.cycle()
    assert right.status["server"] == "ok"
    right.start_trace("1.1.1.1", "manual").result(timeout=5)
    assert right.status["last_traceroute"]["sent"] is True
