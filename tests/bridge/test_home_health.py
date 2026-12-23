import time

from nc.core import state
from nc.core.events import emit
from nc.db import repo_incidents


def _get(clients):
    remote, _ = clients
    r = remote.get("/api/v2/home-health")
    assert r.status_code == 200, r.text
    return r.json()


def test_unknown_without_data(clients):
    d = _get(clients)
    assert d["level"] == "unknown" and d["label"] == "Heimnetz"
    assert d["open_incidents"] == 0 and d["incidents"] == [] and d["version"]


def test_ok_with_data_and_outside_problems_ignored(clients):
    state.gateway_health.update({"cpu": 10, "levels": {"cpu": "ok"}})
    emit("bridge", "critical", "bridge_alert", "Speed-Monitor: WAN1 ausgefallen")
    emit("unifi", "critical", "wan_status", "WAN-Status: offline")
    emit("server", "critical", "internet_ping_timeout", "Dauerping zu Internet (1.1.1.1): keine Antwort")
    emit("server", "warning", "internet_ping_latency", "Dauerping zu Internet (1.1.1.1): Latenzspitze 300 ms")
    d = _get(clients)
    assert d["level"] == "ok" and d["text"] == "Heimnetz in Ordnung" and d["reasons"] == []


def test_internet_ping_detected_by_category_not_text(clients):
    """Die Kategorie entscheidet, nicht der Text; Gateway-Ping zählt weiter als drinnen."""
    state.gateway_health.update({"cpu": 10, "levels": {"cpu": "ok"}})
    emit("server", "critical", "internet_ping_timeout", "irgendein Text ohne Ziel")
    assert _get(clients)["level"] == "ok"
    emit("server", "critical", "ping_timeout", "Dauerping zu Gateway (192.168.1.1): keine Antwort")
    d = _get(clients)
    assert d["level"] == "critical" and d["reasons"] == ["Dauerping zu Gateway (192.168.1.1): keine Antwort"]


def test_legacy_internet_ping_events_still_ignored(clients):
    """Ereignisse von vor dem Update (alte Kategorie, Text „zu Internet“) zählen als draußen."""
    state.gateway_health.update({"cpu": 10, "levels": {"cpu": "ok"}})
    emit("server", "critical", "ping_timeout", "Dauerping zu Internet (1.1.1.1): keine Antwort")
    emit("server", "warning", "ping_latency", "Dauerping zu Internet (1.1.1.1): Latenzspitze 300 ms (Warnung ab 80 ms)")
    assert _get(clients)["level"] == "ok"


def test_inside_event_and_gateway(clients):
    emit("unifi", "warning", "port_errors", "Port 3 an 'Switch EG': +12 Fehler")
    state.gateway_health.update({"levels": {"cpu": "critical"}})
    d = _get(clients)
    assert d["level"] == "critical"
    assert "Port 3 an 'Switch EG': +12 Fehler" in d["reasons"] and "Router-CPU erhöht" in d["reasons"]


def test_incidents_counted_except_outside(clients):
    i1 = repo_incidents.open_incident("WLAN 1.OG ausgelastet", scope={"floor": "1.OG"})
    repo_incidents.open_incident("Leitung gestört", scope={"area": "internet"})
    repo_incidents.open_incident("Switch weg", scope={"level": "critical"}, opened_ts=time.time() - 60)
    d = _get(clients)
    assert d["open_incidents"] == 2
    assert {i["title"] for i in d["incidents"]} == {"WLAN 1.OG ausgelastet", "Switch weg"}
    assert d["level"] == "critical"
    assert d["text"] == "WLAN 1.OG ausgelastet"
    assert any(i["id"] == i1 for i in d["incidents"])


def test_toggle_off_mutes_category(clients, set_settings):
    set_settings(monitor_ports=False)
    state.gateway_health.update({"levels": {}})
    emit("unifi", "warning", "port_errors", "Port 3 Fehler")
    assert _get(clients)["level"] == "ok"
