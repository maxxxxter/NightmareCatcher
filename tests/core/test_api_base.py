"""Endpunkte der Basis: Ingest, Befehlskanal, Sicherheit (F17), Admin, Meta."""
import time


def _report(**extra):
    body = {"device_name": "Notebook", "floor": "1.OG", "ts": time.time(),
            "measurements": [{"target_label": "Gateway", "target_ip": "192.168.1.1", "sent": 8, "received": 6,
                              "avg_latency_ms": 4.2, "jitter_ms": 1.1}]}
    body.update(extra)
    return body


def test_report_stores_wifi_telemetry_and_client(clients):
    from nc.db import repo_clients, repo_measurements
    remote, _ = clients
    r = remote.post("/api/report", json=_report(rssi_dbm=-71, band="5", bssid="aa:bb:cc:dd:ee:01",
                                                 tx_rate_mbps=433.3, mac="11:22:33:44:55:66",
                                                 connection_type="wlan", wlan_channel=36))
    assert r.status_code == 200 and r.json() == {"status": "ok", "commands": []}
    st = repo_measurements.device_status(60, 1, 8, 10, 40)[0]
    assert st["rssi_dbm"] == -71 and st["band"] == "5" and st["tx_rate_mbps"] == 433.3
    assert st["loss_percent"] == 25.0
    assert repo_clients.get("11:22:33:44:55:66")["name"] == "Notebook"
    assert repo_clients.samples("11:22:33:44:55:66", 0)[0]["bssid"] == "aa:bb:cc:dd:ee:01"


def test_report_v1_agent_still_accepted(clients):
    remote, _ = clients
    body = _report(connection_type="wlan", wlan_signal_percent=80, wlan_channel=6,
                   events=[{"severity": "warning", "category": "jitter", "message": "Jitter 30 ms"}])
    assert remote.post("/api/report", json=body).status_code == 200


def test_report_rejects_bad_severity_and_foreign_category(clients):
    from nc.db import repo_events
    remote, _ = clients
    for ev in ({"severity": "fatal", "category": "jitter", "message": "x"},
               {"severity": "critical", "category": "gateway_reboot", "message": "vorgetäuscht"},
               {"severity": "critical", "category": "unbekannt", "message": "x"}):
        assert remote.post("/api/report", json=_report(events=[ev])).status_code == 422
    assert repo_events.since(0) == []


def test_report_clamps_future_timestamp_and_received(clients):
    from nc.db import repo_measurements
    remote, _ = clients
    body = _report(ts=time.time() + 10 * 86400)
    body["measurements"][0]["received"] = 99  # mehr empfangen als gesendet
    remote.post("/api/report", json=body)
    row = repo_measurements.latest_per_device_target()[0]
    assert row["ts"] <= time.time() + 1 and row["loss_percent"] == 0.0


def test_command_channel_roundtrip(clients):
    remote, local = clients
    # Aufträge von Hand anlegen ist Admin-Sache (lokal oder mit Passwort)
    assert remote.post("/api/v2/agent/commands", json={"device_name": "Notebook", "kind": "measure_now"}
                       ).status_code == 403
    cid = local.post("/api/v2/agent/commands", json={"device_name": "Notebook", "kind": "traceroute",
                                                       "payload": {"target": "1.1.1.1"}}).json()["id"]
    assert local.post("/api/v2/agent/commands", json={"device_name": "x", "kind": "rm -rf"}).status_code == 422
    cmds = remote.post("/api/report", json=_report()).json()["commands"]
    assert [c["id"] for c in cmds] == [cid] and cmds[0]["payload"]["target"] == "1.1.1.1"
    assert remote.get("/api/v2/agent/commands", params={"device": "Notebook"}).json() == {"commands": []}
    tr = remote.post("/api/v2/traceroute", json={
        "device_name": "Notebook", "target": "1.1.1.1", "trigger": "command", "command_id": cid,
        "hops": [{"hop": 1, "ip": "192.168.1.1", "rtt_ms": [1.0, 1.2, 0.9]},
                 {"hop": 2, "ip": None, "rtt_ms": [None, None, None]},
                 {"hop": 3, "ip": "1.1.1.1", "rtt_ms": [9.5, 9.1, 9.9]}]})
    assert tr.status_code == 200
    from nc.db import repo_agent_commands, repo_events
    assert repo_agent_commands.get(cid)["done_ts"] is not None
    listed = remote.get("/api/v2/traceroutes").json()
    assert listed[0]["hops"][2]["ip"] == "1.1.1.1"
    assert any(e["category"] == "traceroute" and "1 ohne Antwort" in e["message"] for e in repo_events.since(0))
    assert remote.post(f"/api/v2/agent/commands/{cid}/result",
                       json={"device_name": "Notebook", "result": {}}).status_code == 404


def test_agent_token_required_when_set(clients):
    from nc.settings import store
    remote, _ = clients
    store.update({"agent_token": "s3cret-token"})
    assert remote.post("/api/report", json=_report()).status_code == 401
    assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "falsch"}).status_code == 401
    assert remote.post("/api/report", json=_report(), headers={"X-Agent-Token": "s3cret-token"}).status_code == 200
    assert remote.get("/api/v2/agent/commands", params={"device": "Notebook"},
                      headers={"Authorization": "Bearer s3cret-token"}).status_code == 200
    assert remote.post("/api/v2/traceroute", json={"device_name": "N", "target": "x"}).status_code == 401
    # Token erscheint in den Einstellungen nur maskiert
    _, local = clients
    assert local.get("/api/v2/admin/settings").json()["agent_token"] is True
    assert local.get("/api/v2/admin/status").json()["agent_token_set"] is True


def test_proxy_headers_are_not_local(clients):
    _, local = clients
    assert local.get("/api/v2/admin/settings").status_code == 200
    for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
        r = local.get("/api/v2/admin/settings", headers={header: "203.0.113.9"})
        assert r.status_code == 403, header
    assert local.get("/api/v2/admin/status", headers={"X-Forwarded-For": "1.2.3.4"}).json()["local"] is False


def test_login_rate_limit(clients):
    from urllib.parse import quote
    remote, local = clients
    local.put("/api/v2/admin/password", json={"password": "richtig-123"})
    for _ in range(5):
        assert remote.get("/api/v2/admin/settings", headers={"X-Admin-Password": "falsch"}).status_code == 401
    r = remote.get("/api/v2/admin/settings", headers={"X-Admin-Password": quote("richtig-123")})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert local.get("/api/v2/admin/settings").status_code == 200  # lokal unberührt


def test_settings_put_validates_types(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={"watch_warn_ms": "viel", "theme": "lila"})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"watch_warn_ms", "theme"}
    r = local.put("/api/v2/admin/settings", json={"watch_warn_ms": "150", "theme": "hell"})
    assert r.status_code == 200 and r.json()["watch_warn_ms"] == 150 and r.json()["theme"] == "hell"


def test_settings_schema_and_defaults_open(clients):
    remote, _ = clients
    schema = remote.get("/api/v2/admin/settings/schema").json()
    keys = {s["key"]: s for s in schema["settings"]}
    assert keys["unifi_api_key"]["secret"] is True and keys["theme"]["choices"] == ["unifi", "hell", "radler"]
    assert "general" in schema["groups"]
    defaults = remote.get("/api/v2/admin/settings/defaults").json()
    assert "unifi_password" not in defaults and defaults["theme"] == "unifi"


def test_export_import_roundtrip(clients):
    _, local = clients
    local.put("/api/v2/admin/settings", json={"watch_warn_ms": 222, "mail_password": "pw"})
    plain = local.get("/api/v2/admin/settings/export").json()     # P11: ohne Zugangsdaten
    assert "mail_password" not in plain["nightmarecatcher_settings"] and plain["secrets_omitted"] == ["mail_password"]
    exported = local.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": True}).json()
    assert exported["nightmarecatcher_settings"]["mail_password"] == "pw" and exported["secrets_included"] is True
    exported["nightmarecatcher_settings"]["watch_warn_ms"] = 333
    exported["nightmarecatcher_settings"]["speedtest_interval_hours"] = 6  # Altlast wird ignoriert
    r = local.post("/api/v2/admin/settings/import", json=exported).json()
    assert r["success"] is True
    assert local.get("/api/v2/admin/settings").json()["watch_warn_ms"] == 333


def test_meta_categories_and_version(clients):
    remote, _ = clients
    meta = remote.get("/api/v2/meta/categories").json()
    assert meta["categories"]["lan_saturation"]["area"] == "lan"
    assert meta["severities"]["critical"] == "KRITISCH" and "internet" in meta["areas"]
    assert remote.get("/api/version").json()["current"].startswith("v2.")
    assert remote.get("/api/v2/meta/floors").json() == ["Keller", "EG", "1.OG", "2.OG"]


def test_legacy_v1_endpoints_removed(clients):
    """Nur die alte Übersicht/Einstellungsseite brauchte diese Pfade; sie sind mit ihr entfallen."""
    remote, local = clients
    for path in ("/api/unifi/throughput", "/api/speedtest", "/api/heatmap", "/api/history", "/api/server-pings",
                 "/api/gateway/health", "/api/status", "/api/events", "/api/unifi/devices", "/api/floors"):
        assert remote.get(path).status_code == 404, path
    for path in ("/api/settings", "/api/settings/defaults", "/api/settings/export", "/api/autostart",
                 "/api/admin/status"):
        assert local.get(path).status_code == 404, path


def test_v14_agent_endpoints_kept(clients):
    """Ein v1.4-Agent ruft /api/report und /api/ping; die v1.4-Oberfläche des Agenten nichts weiter."""
    remote, _ = clients
    assert remote.get("/api/ping").json()["status"] == "ok"
    assert remote.post("/api/report", json=_report()).status_code == 200
    assert remote.get("/api/version").status_code == 200


def test_events_v2_filters(clients):
    from nc.core.events import emit
    remote, _ = clients
    emit("server", "warning", "ping_latency", "a", device_name="X")
    emit("server", "critical", "ping_timeout", "b", device_name="Y")
    emit("user", "info", "user_marker", "c")
    assert [e["message"] for e in remote.get("/api/v2/events", params={"severity": "critical"}).json()] == ["b"]
    assert len(remote.get("/api/v2/events", params={"category": "ping_latency,user_marker"}).json()) == 2
    assert remote.get("/api/v2/events", params={"range": "1y"}).status_code == 422


def test_v1_mark_creates_event(clients):
    remote, _ = clients
    r = remote.post("/api/mark", json={"note": "Video ruckelt"}).json()
    assert r["status"] == "ok" and r["event_id"]
    events = remote.get("/api/v2/events").json()
    assert events[0]["category"] == "user_marker" and "Video ruckelt" in events[0]["message"]


def test_health_summary_reflects_events(clients):
    from nc.core.events import emit
    remote, _ = clients
    assert remote.get("/api/health-summary").json()["level"] == "unknown"
    remote.post("/api/report", json=_report())
    emit("server", "critical", "ping_timeout", "Gateway antwortet nicht")
    hs = remote.get("/api/health-summary").json()
    assert hs["level"] == "critical" and any("Gateway" in r for r in hs["reasons"])
