"""Fehlversuche mit dem Agent-Token werden wie beim Admin-Passwort begrenzt."""


def _report():
    return {"device_name": "PC", "floor": "EG", "ts": 0, "measurements": [], "events": []}


def test_agent_token_failures_rate_limited(clients):
    from nc.settings import store
    remote, local = clients
    store.update({"agent_token": "richtig"})
    for _ in range(5):
        assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "falsch"}).status_code == 401
    r = remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "richtig"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert "Agent-Token" in r.json()["detail"]
    # andere Adresse ist nicht betroffen, Admin-Zähler auch nicht
    assert local.post("/api/report", json=_report(), headers={"X-Agent-Token": "richtig"}).status_code == 200


def test_agent_success_resets_counter(clients):
    from nc.settings import store
    remote, _ = clients
    store.update({"agent_token": "richtig"})
    for _ in range(4):
        remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "falsch"})
    assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "richtig"}).status_code == 200
    for _ in range(4):
        assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "x"}).status_code == 401


def test_no_token_set_no_limit(clients):
    remote, _ = clients
    for _ in range(8):
        assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "egal"}).status_code == 200
