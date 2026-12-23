"""POST /api/v2/agent/commands: Admin, Payload je Art geprüft, höchstens 20 offene Aufträge."""
import pytest


def _post(c, kind, payload=None, device="PC"):
    body = {"device_name": device, "kind": kind}
    if payload is not None:
        body["payload"] = payload
    return c.post("/api/v2/agent/commands", json=body)


def test_requires_admin(clients):
    remote, local = clients
    assert _post(remote, "measure_now").status_code == 403
    assert _post(local, "measure_now").status_code == 200


@pytest.mark.parametrize("kind,payload", [
    ("traceroute", {"target": "-w 9999 1.1.1.1"}),
    ("traceroute", {"target": "1.1.1.1;calc"}),
    ("traceroute", {"trigger": "evil"}),
    ("traceroute", {"target": "1.1.1.1", "cmd": "x"}),
    ("traceroute", {"target": 5}),
    ("measure_now", {"target": "1.1.1.1"}),
    ("measure_now", {"trigger": "jetzt"}),
])
def test_bad_payload_rejected(clients, kind, payload):
    _, local = clients
    assert _post(local, kind, payload).status_code == 422


def test_good_payloads_stored_normalized(clients):
    from nc.db import repo_agent_commands
    _, local = clients
    cid = _post(local, "traceroute", {"target": "one.one.one.one", "trigger": "mark"}).json()["id"]
    assert repo_agent_commands.get(cid)["payload"] == {"target": "one.one.one.one", "trigger": "mark"}
    cid = _post(local, "traceroute", {}).json()["id"]
    assert repo_agent_commands.get(cid)["payload"] == {}
    cid = _post(local, "measure_now", {"trigger": "manual"}).json()["id"]
    assert repo_agent_commands.get(cid)["payload"] == {"trigger": "manual"}


def test_open_commands_capped_per_device(clients):
    from nc.api.ingest import MAX_OPEN_COMMANDS
    remote, local = clients
    for _ in range(MAX_OPEN_COMMANDS):
        assert _post(local, "measure_now").status_code == 200
    r = _post(local, "measure_now")
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert _post(local, "measure_now", device="Anderes").status_code == 200
    # abgeholt, aber nicht erledigt zählt weiter; erledigt gibt Platz frei
    cmds = remote.get("/api/v2/agent/commands", params={"device": "PC"}).json()["commands"]
    assert _post(local, "measure_now").status_code == 429
    remote.post(f"/api/v2/agent/commands/{cmds[0]['id']}/result", json={"device_name": "PC", "result": {}})
    assert _post(local, "measure_now").status_code == 200
