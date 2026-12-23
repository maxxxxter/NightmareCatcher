"""MQTT gegen einen lokalen Attrappen-Broker und die Endpunkte /api/v2/notify/*."""
import json
import time


def _wait(pred, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def _mqtt_settings(port, **kw):
    from nc.settings import store
    store.update({"mqtt_enabled": True, "mqtt_host": "127.0.0.1", "mqtt_port": port, **kw})
    return store.get_all(mask_secrets=False)


def test_remaining_length_encoding():
    from nc.notify import mqtt
    assert mqtt._remaining_length(0) == b"\x00"
    assert mqtt._remaining_length(127) == b"\x7f"
    assert mqtt._remaining_length(128) == b"\x80\x01"
    assert mqtt._remaining_length(16383) == b"\xff\x7f"


def test_publish_state_with_discovery(notify_db, fake_broker):
    from nc.core.events import emit
    from nc.db import repo_incidents
    from nc.notify import mqtt
    s = _mqtt_settings(fake_broker.port, mqtt_username="ha", mqtt_password="pw")
    emit("unifi", "warning", "wifi_congestion", "Kanal 6 zu 78 %", device_name="AP 1.OG")
    repo_incidents.open_incident("AP 1.OG überlastet")
    state = mqtt.publish_state(s)
    assert state["status"] == "warning" and state["open_incidents"] == 1 and state["areas"]["wlan"] == "warning"
    assert _wait(lambda: fake_broker.by_topic("nightmarecatcher/state"))
    c = fake_broker.connects[0]
    assert c["level"] == 4 and c["flags"] & 0xC0 == 0xC0 and c["fields"][1:] == ["ha", "pw"]
    st = fake_broker.by_topic("nightmarecatcher/state")[0]
    assert st["retain"] and json.loads(st["payload"])["incident_title"] == "AP 1.OG überlastet"
    assert fake_broker.by_topic("nightmarecatcher/availability")[0]["payload"] == "online"
    cfg = fake_broker.by_topic("homeassistant/binary_sensor/nightmarecatcher/problem/config")[0]
    assert cfg["retain"] and json.loads(cfg["payload"])["device_class"] == "problem"
    n_cfg = len([m for m in fake_broker.messages if m["topic"].startswith("homeassistant/")])
    # Zweiter Durchgang: Discovery nicht erneut
    mqtt.publish_state(s)
    assert _wait(lambda: len(fake_broker.by_topic("nightmarecatcher/state")) == 2)
    assert len([m for m in fake_broker.messages if m["topic"].startswith("homeassistant/")]) == n_cfg


def test_state_ok_without_events(notify_db, fake_broker):
    from nc.notify import mqtt
    s = _mqtt_settings(fake_broker.port, mqtt_ha_discovery=False, mqtt_topic_prefix="nc/home")
    assert mqtt.publish_state(s)["status"] == "ok"
    assert _wait(lambda: fake_broker.by_topic("nc/home/state"))
    assert not [m for m in fake_broker.messages if m["topic"].startswith("homeassistant/")]


def test_broker_rejects_credentials(notify_db, fake_broker):
    import pytest
    from nc.notify import mqtt
    fake_broker.rc = 4
    s = _mqtt_settings(fake_broker.port)
    with pytest.raises(mqtt.MqttError, match="Passwort"):
        mqtt.publish_state(s)
    assert "Passwort" in mqtt.status()["last_error"]


def test_mqtt_as_notification_channel(notify_db, fake_broker):
    from nc.core.events import emit
    from nc.notify import dispatcher
    _mqtt_settings(fake_broker.port)
    emit("agent", "critical", "disconnect", "TV-Box weg", device_name="TV-Box")
    now = time.time()
    dispatcher.DISPATCHER.step(now)
    dispatcher.DISPATCHER.step(now + dispatcher.LOOSE_HOLD_SECONDS)       # lose Ereignisse warten eine Runde
    assert _wait(lambda: fake_broker.by_topic("nightmarecatcher/notification"))
    payload = json.loads(fake_broker.by_topic("nightmarecatcher/notification")[0]["payload"])
    assert payload["title"] == "TV-Box weg" and payload["level"] == "critical"


# --- API ---------------------------------------------------------------------

def test_api_requires_admin(clients):
    remote, local = clients
    assert remote.get("/api/v2/notify/status").status_code in (401, 403)
    assert local.get("/api/v2/notify/status").status_code == 200


def test_api_status_and_log(clients, fake_http):
    from nc.settings import store
    store.update({"notify_ntfy_enabled": True, "notify_ntfy_url": fake_http.url, "notify_ntfy_topic": "t"})
    _, local = clients
    r = local.post("/api/v2/notify/test", json={"channel": "ntfy"}).json()
    assert r["success"] is True and fake_http.requests[0]["json"]["title"] == "Test-Benachrichtigung"
    st = local.get("/api/v2/notify/status").json()
    ntfy = next(c for c in st["channels"] if c["channel"] == "ntfy")
    assert ntfy["configured"] and ntfy["last_sent_ts"] and ntfy["last_error"] is None
    assert st["quiet_hours"]["valid"] is False
    log = local.get("/api/v2/notify/log?channel=ntfy").json()
    assert log[0]["status"] == "sent"


def test_api_test_with_unsaved_settings_and_errors(clients, fake_http):
    _, local = clients
    r = local.post("/api/v2/notify/test", json={"channel": "gotify", "notify_gotify_url": fake_http.url,
                                                "notify_gotify_token": "neu"}).json()
    assert r["success"] and fake_http.requests[0]["headers"]["x-gotify-key"] == "neu"
    assert local.post("/api/v2/notify/test", json={"channel": "fax"}).json()["success"] is False
    assert "nicht vollständig" in local.post("/api/v2/notify/test", json={"channel": "webhook"}).json()["message"]
    fake_http.status = 500
    r = local.post("/api/v2/notify/test", json={"channel": "webhook", "notify_webhook_url": fake_http.url}).json()
    assert r["success"] is False and "500" in r["message"]


def test_api_test_never_sends_saved_token_to_other_server(clients, fake_http):
    from nc.settings import store
    store.update({"notify_ntfy_url": "https://ntfy.example.org", "notify_ntfy_topic": "t",
                  "notify_ntfy_token": "geheim"})
    _, local = clients
    local.post("/api/v2/notify/test", json={"channel": "ntfy", "notify_ntfy_url": fake_http.url})
    assert "authorization" not in fake_http.requests[0]["headers"]


def test_api_mqtt_publish(clients, fake_broker):
    _, local = clients
    r = local.post("/api/v2/notify/mqtt/publish", json={"mqtt_host": "127.0.0.1", "mqtt_port": fake_broker.port}).json()
    assert r["success"] and "ok" in r["message"]
    assert _wait(lambda: fake_broker.by_topic("nightmarecatcher/state"))
