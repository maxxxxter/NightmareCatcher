"""Fehlender/leerer X-Admin-Password-Header zählt nicht als Fehlversuch."""


def test_missing_password_header_not_counted(clients):
    from nc.core import auth
    remote, _ = clients
    auth.set_password("geheim")
    for headers in ({}, {"X-Admin-Password": ""}) * 5:
        assert remote.get("/api/v2/admin/settings", headers=headers).status_code == 401
    assert remote.get("/api/v2/admin/settings", headers={"X-Admin-Password": "geheim"}).status_code == 200


def test_wrong_password_still_counted(clients):
    from nc.core import auth
    remote, _ = clients
    auth.set_password("geheim")
    for _ in range(5):
        assert remote.get("/api/v2/admin/settings", headers={"X-Admin-Password": "falsch"}).status_code == 401
    assert remote.get("/api/v2/admin/settings", headers={"X-Admin-Password": "geheim"}).status_code == 429


def test_missing_agent_token_not_counted(clients):
    from nc.settings import store
    remote, _ = clients
    store.update({"agent_token": "richtig"})
    body = {"device_name": "PC", "floor": "EG", "ts": 0, "measurements": [], "events": []}
    for _ in range(7):
        assert remote.post("/api/report", json=body).status_code == 401
    assert remote.post("/api/report", json=body, headers={"X-Agent-Token": "richtig"}).status_code == 200
