"""P10-A2: Geheimnisse leeren über PUT /api/v2/admin/settings mit {"_clear": [...]}."""
import time


def _report():
    return {"device_name": "Notebook", "floor": "EG", "ts": time.time(),
            "measurements": [{"target_label": "Gateway", "target_ip": "192.168.1.1", "sent": 4, "received": 4,
                              "avg_latency_ms": 2.0, "jitter_ms": 0.5}]}


def test_clear_agent_token_disables_agent_protection(clients):
    remote, local = clients
    assert local.put("/api/v2/admin/settings", json={"agent_token": "s3cret-token"}).status_code == 200
    assert remote.post("/api/report", json=_report()).status_code == 401
    # "" behält das Geheimnis weiterhin
    assert local.put("/api/v2/admin/settings", json={"agent_token": ""}).json()["agent_token"] is True
    r = local.put("/api/v2/admin/settings", json={"_clear": ["agent_token"]})
    assert r.status_code == 200 and r.json()["agent_token"] is False
    assert local.get("/api/v2/admin/status").json()["agent_token_set"] is False
    assert remote.post("/api/report", json=_report()).status_code == 200


def test_clear_only_secrets_and_all_or_nothing(clients):
    from nc.settings import store
    _, local = clients
    store.update({"unifi_api_key": "key-1", "mqtt_password": "pw"})
    r = local.put("/api/v2/admin/settings", json={"theme": "hell", "_clear": ["unifi_api_key", "theme", "gibtsnicht"]})
    assert r.status_code == 422
    assert set(r.json()["errors"]) == {"theme", "gibtsnicht"}
    assert store.get("unifi_api_key") == "key-1" and store.get("theme") == "unifi"   # nichts geschrieben
    assert local.put("/api/v2/admin/settings", json={"_clear": "unifi_api_key"}).status_code == 422
    # setzen und leeren gleichzeitig ist ein Widerspruch
    r = local.put("/api/v2/admin/settings", json={"unifi_api_key": "neu", "_clear": ["unifi_api_key"]})
    assert r.status_code == 422 and "unifi_api_key" in r.json()["errors"]
    # ungültiger anderer Wert verhindert auch das Leeren
    r = local.put("/api/v2/admin/settings", json={"theme": "lila", "_clear": ["unifi_api_key"]})
    assert r.status_code == 422 and store.get("unifi_api_key") == "key-1"
    # Erfolgsfall mit gleichzeitiger normaler Änderung, auch über den v1-Alias
    r = local.put("/api/settings", json={"theme": "hell", "_clear": ["unifi_api_key", "mqtt_password"]})
    assert r.status_code == 200
    assert r.json()["unifi_api_key"] is False and r.json()["mqtt_password"] is False
    assert store.get("theme") == "hell" and store.get("unifi_api_key") == ""


def test_clear_requires_admin(clients):
    remote, _ = clients
    assert remote.put("/api/v2/admin/settings", json={"_clear": ["agent_token"]}).status_code == 403
