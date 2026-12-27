"""Gesamtprobe (Paket P10-C): echter Server-Prozess, zwei echte Agenten-Prozesse,
simulierter UniFi-Controller, simulierter Speed-Monitor, Benachrichtigungs-Attrappen.

Ablauf
1. Attrappen starten, Server (``server/run.py``) mit leerer Temp-DB starten,
   Einstellungen über die Admin-API setzen (UniFi, Brücke, alle Kanäle, kurze Intervalle).
2. Zwei Agenten (``agent/agent.py`` im CLI-Betrieb) starten. Ping/Traceroute sind
   Attrappen (im Container gibt es kein ICMP), gesteuert über ``fake-ping.json``.
3. Grundzustand prüfen (Heimnetz grün, Topologie, Tachos, Clients, Brücke).
4. Störung einspielen: CRC-Fehler, Link 1000 → 100 Mbit/s, Uplink 95 % ausgelastet,
   AP-Kanalauslastung 92 %, Client roamt, neues Gerät, Controller-Log/Alarm,
   Paketverlust bei einem Agenten, ein Internet-Ziel unerreichbar.
5. Verfolgen: Ereignisse → Diagnose/Störungsfall → Benachrichtigung an die
   Attrappen (ntfy, Gotify, Webhook, Mail, MQTT); Marker mit device_name →
   Traceroute-Auftrag → Antwort des Agenten; Webhook des Speed-Monitors (Ausfall/Ende);
   Rückfall auf die Integration API; Screenshots.

Start:  ``NC_E2E=1 python -m pytest tests/e2e -q`` (Dauer ca. 80 s). Ohne ``NC_E2E=1`` läuft
nur die schnelle Migrationsprobe (``test_migration_v14.py``) mit, ``NC_E2E=0`` schaltet beides ab.
Screenshots landen in ``NC_E2E_SCREENSHOTS`` (Standard ``/mnt/project-files/p10-gesamttest/``);
ohne Node/Playwright werden sie übersprungen.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from .conftest import (
    E2E_FULL, ROOT, SCREENSHOT_DIR, Api, agent_config, free_port, node_playwright_available, start_agent,
    start_new_server, wait_until, write_ping_file,
)
from .fakes import notify_sinks, speed_monitor, unifi_controller as uc

pytestmark = [pytest.mark.e2e, pytest.mark.e2e_full]

BRIDGE_TOKEN = "e2e-bridge-token"
LEVELS = {"ok", "warning", "critical", "unknown"}
SEVERITIES = {"info", "warning", "critical"}

# Die Ping-Attrappe beantwortet nur, was hier steht (plus 127.0.0.0/8). 192.168.1.1 und 1.1.1.1
# sind die Standard-Ziele des Server-Dauerpings, damit schon die ersten Pings vor dem Setzen der
# Einstellungen eine Antwort bekommen.
PING_NORMAL = {
    "192.168.1.1": {"rtt": 0.6, "jitter": 0.1, "loss": 0},       # Gateway
    "1.1.1.1": {"rtt": 10.5, "jitter": 0.5, "loss": 0},          # Standard-Internet-Ziel
    "198.51.100.7": {"rtt": 11.0, "jitter": 0.8, "loss": 0},     # Internet-Referenz des Servers
    "198.51.100.10": {"rtt": 14.0, "jitter": 1.0, "loss": 0},    # Internet von PC-Buero
    "198.51.100.20": {"rtt": 13.0, "jitter": 0.6, "loss": 0},    # Internet von PC-Wohnzimmer
    "192.0.2.1": {"rtt": 15.0, "jitter": 0.5, "loss": 0},        # zweites Internet-Ziel von PC-Wohnzimmer
}
PING_STOERUNG = {
    "192.168.1.1": {"rtt": 0.6, "jitter": 0.1, "loss": 0},
    "1.1.1.1": {"rtt": 10.5, "jitter": 0.5, "loss": 0},
    "198.51.100.7": {"rtt": 11.0, "jitter": 0.8, "loss": 0},
    "198.51.100.10": {"rtt": 95.0, "jitter": 35.0, "loss": 50},  # PC-Buero hinter dem vollen Uplink
    "198.51.100.20": {"rtt": 13.0, "jitter": 0.6, "loss": 0},
    # 192.0.2.1 fehlt -> unerreichbar (100 % Verlust)
}
AGENT1_WLAN = {"connection_type": "WLAN", "ssid": "Zuhause", "wlan_signal_percent": 66, "rssi_dbm": -67,
               "wlan_channel": 44, "band": "5", "bssid": "aa:bb:cc:dd:e2:20", "tx_rate_mbps": 400.0,
               "mac": uc.AGENT1_MAC}


def model(name):
    from nc.api import models
    return getattr(models, name)


def validate(name: str, data):
    return model(name).model_validate(data)


class Stack:
    """Alles, was die Tests der Gesamtprobe brauchen."""
    tmp: Path
    api: Api
    url: str


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    if not E2E_FULL:
        pytest.skip("nur mit NC_E2E=1")
    st = Stack()
    st.tmp = tmp = tmp_path_factory.mktemp("gesamtprobe")
    st.logs = tmp / "logs"
    st.logs.mkdir()
    write_ping_file(tmp, PING_NORMAL)

    st.ctrl, st.ctrl_srv = uc.start()
    st.mon, st.mon_srv = speed_monitor.start()
    st.sink = notify_sinks.HttpSink()
    st.smtp = notify_sinks.SmtpSink()
    st.mqtt = notify_sinks.MqttSink()
    procs = []
    try:
        port = free_port()
        st.url = f"http://127.0.0.1:{port}"
        st.server = start_new_server(tmp, tmp / "nc.db", port, st.logs)
        procs.append(st.server)
        st.api = Api(st.url, tmp / "nc.db")

        settings = {
            "server_module_enabled": True,   # P11: Agenten nur mit Server-Modul (bindet neu, config: 127.0.0.1)
            "unifi_enabled": True, "unifi_controller_url": st.ctrl_srv.url, "unifi_username": uc.USERNAME,
            "unifi_password": uc.PASSWORD, "unifi_api_key": uc.API_KEY, "unifi_site": "default",
            "unifi_poll_interval_seconds": 10,
            "server_ping_interval_seconds": 2, "ping_target_local": "192.168.1.1",
            "ping_target_internet": "198.51.100.7",
            "watch_targets": [{"name": "Attrappen-Dienst", "host": "127.0.0.1", "port": st.sink.server.port}],
            "stale_after_seconds": 30, "event_cooldown_seconds": 60,
            "bridge_enabled": True, "bridge_prom_url": f"{st.mon_srv.url}/metrics", "bridge_poll_seconds": 10,
            "bridge_webhook_token": BRIDGE_TOKEN,
            "notify_min_severity": "warning", "notify_bundle_minutes": 0,
            "notify_ntfy_enabled": True, "notify_ntfy_url": f"{st.sink.url}/ntfy", "notify_ntfy_topic": "nc-e2e",
            "notify_ntfy_token": "ntfy-geheim",
            "notify_gotify_enabled": True, "notify_gotify_url": f"{st.sink.url}/gotify",
            "notify_gotify_token": "gotify-app-token",
            "notify_webhook_enabled": True, "notify_webhook_url": f"{st.sink.url}/hook",
            "mail_enabled": True, "mail_instant_alerts": True, "mail_smtp_host": "127.0.0.1",
            "mail_smtp_port": st.smtp.port, "mail_use_tls": False, "mail_username": "nc@example.org",
            "mail_password": "smtp-geheim", "mail_from": "nc@example.org", "mail_to": "admin@example.org",
            "mqtt_enabled": True, "mqtt_host": "127.0.0.1", "mqtt_port": st.mqtt.port,
            "mqtt_topic_prefix": "nc-e2e",
            "theme": "unifi",
        }
        r = st.api.put("/api/v2/admin/settings", json=settings)
        assert r.status_code == 200, r.text
        st.settings_response = r.json()

        a1 = agent_config(tmp / "agent1.yaml", name="PC-Buero", floor="1.OG", server_url=st.url,
                          gateway="192.168.1.1", internet=["198.51.100.10"])
        a2 = agent_config(tmp / "agent2.yaml", name="PC-Wohnzimmer", floor="EG", server_url=st.url,
                          gateway="192.168.1.1", floor_switch="127.0.0.3", internet=["198.51.100.20", "192.0.2.1"])
        st.agent1 = start_agent(tmp, st.logs, a1, "agent-PC-Buero", mac=uc.AGENT1_MAC, wlan=AGENT1_WLAN)
        st.agent2 = start_agent(tmp, st.logs, a2, "agent-PC-Wohnzimmer", mac=uc.AGENT2_MAC)
        procs += [st.agent1, st.agent2]

        # Grundzustand abwarten: UniFi (alte API), beide Agenten, Speed-Monitor
        wait_until(lambda: st.api.json("/api/v2/lan/throughput")["source"] == "legacy", 40, what="UniFi-Abruf")
        wait_until(lambda: all(st.api.json(f"/api/v2/latency/distribution?device={n}&range=1h")["count"] > 0
                               for n in ("PC-Buero", "PC-Wohnzimmer")), 30, what="Agenten-Reports")
        wait_until(lambda: (st.api.json("/api/v2/bridge/status").get("prometheus") or {}).get("last_ok_ts"),
                   30, what="Speed-Monitor-Abruf")
        yield st
    finally:
        for p in reversed(procs):
            p.stop()
        if getattr(st, "api", None):
            st.api.close()
        for s in (st.sink, st.smtp, st.mqtt):
            s.stop()
        st.ctrl_srv.stop()
        st.mon_srv.stop()


def _dump_logs(st) -> str:
    return "\n".join(f"--- {p.name} ---\n{p.log()[-2500:]}" for p in (st.server, st.agent1, st.agent2))


# --------------------------------------------------------------------------- 1. Grundzustand

def test_01_einstellungen_gesetzt(stack):
    s = stack.api.json("/api/v2/admin/settings")
    assert s["unifi_controller_url"] == stack.ctrl_srv.url
    # Geheimnisse nur als true/false
    for key in ("unifi_password", "unifi_api_key", "bridge_webhook_token", "notify_gotify_token", "mail_password"):
        assert s[key] is True, key
    status = stack.api.json("/api/v2/admin/status")
    validate("AdminStatusOut", status)
    assert status["local"] is True
    loops = stack.api.json("/api/v2/admin/loops")
    names = {lp["name"] for lp in loops}
    assert {"unifi_poll", "server_ping", "diagnosis", "notify_dispatch", "bridge_prometheus"} <= names
    broken = [lp for lp in loops if not lp["running"]]
    assert not broken, broken


def test_02_grundzustand_gruen(stack):
    api = stack.api
    devs = api.json("/api/v2/unifi/devices")
    for d in devs:
        validate("UnifiDeviceOut", d)
    assert {d["device_name"] for d in devs} == {"UDM Pro", "Switch EG", "Switch 1.OG", "AP EG", "AP 1.OG"}
    floors = {d["device_name"]: d["floor"] for d in devs}
    assert floors["Switch 1.OG"] == "1.OG" and floors["AP EG"] == "EG"

    # Agenten-Messungen (v2: Latenz-Verteilung je Gerät und Ziel; /api/status gibt es nicht mehr)
    gw = api.json("/api/v2/latency/distribution?device=PC-Buero&target=Gateway&range=1h")
    validate("LatencyDistributionOut", gw)
    assert gw["count"] >= 1 and gw["loss_percent"] == 0 and gw["p50_ms"] == pytest.approx(0.6, abs=0.2)
    i2 = api.json("/api/v2/latency/distribution?device=PC-Wohnzimmer&target=Internet-2&range=1h")
    assert i2["count"] >= 1 and i2["loss_percent"] == 0
    clients = {c["name"]: c for c in api.json("/api/v2/clients")["items"]}
    assert clients["PC-Buero"]["rssi"] == -67 and clients["PC-Buero"]["band"] == "5"   # WLAN-Werte aus dem Report

    hh = wait_until(lambda: (lambda h: h if h["level"] == "ok" else None)(api.json("/api/v2/home-health")), 25,
                    what="Heimnetz grün", show=lambda: api.json("/api/v2/home-health"))
    validate("HomeHealthOut", hh)
    assert hh["open_incidents"] == 0

    ov = api.json("/api/v2/overview")
    validate("OverviewOut", ov)
    assert [a["area"] for a in ov["areas"]] == ["agents", "lan", "wlan", "gateway", "internet"]
    assert ov["diagnosis"]["level"] in ("ok", "unknown"), ov["diagnosis"]


def test_03_topologie_und_clients(stack):
    api = stack.api
    topo = api.json("/api/v2/topology")
    validate("TopologyOut", topo)
    nodes = {n["id"]: n for n in topo["nodes"]}
    assert nodes[uc.GW]["type"] == "gateway" and nodes[uc.GW]["parent"] is None
    assert nodes[uc.SW_EG]["parent"] == uc.GW
    assert nodes[uc.SW_OG]["parent"] == uc.SW_EG and nodes[uc.SW_OG]["port"] == 3
    assert nodes[uc.AP_OG]["parent"] == uc.SW_OG
    types = {n["type"] for n in topo["nodes"]}
    assert types <= {"gateway", "switch", "ap", "client", "agent", "unknown"}
    # Agent PC-Buero hängt am AP 1.OG
    agent_node = next(n for n in topo["nodes"] if n["name"] == "PC-Buero")
    assert agent_node["parent"] == uc.AP_OG, agent_node

    cl = api.json("/api/v2/clients")
    validate("ClientListOut", cl)
    by_mac = {c["mac"]: c for c in cl["items"]}
    assert by_mac[uc.AGENT1_MAC]["name"] == "PC-Buero" and by_mac[uc.AGENT1_MAC]["is_agent"] is True
    assert by_mac[uc.AGENT1_MAC]["ap_mac"] == uc.AP_OG
    assert by_mac[uc.AGENT2_MAC]["switch_mac"] == uc.SW_EG and by_mac[uc.AGENT2_MAC]["switch_port"] == 4
    assert uc.NAS_MAC in by_mac and uc.TV_MAC in by_mac

    detail = api.json(f"/api/v2/clients/{uc.AGENT1_MAC}?range=1h")
    validate("ClientDetailOut", detail)
    assert detail["samples"], "WLAN-Verlauf fehlt"
    assert {s["source"] for s in detail["samples"]} <= {"agent", "unifi"}


def test_04_tachos_grundzustand(stack):
    api = stack.api
    lan = api.json("/api/v2/lan/throughput?range=1h")
    validate("LanThroughputOut", lan)
    assert lan["source"] == "legacy"
    items = {(i["device_mac"], i["port_idx"]): i for i in lan["items"]}
    # Gateway-Uplink/WAN gehört zum Speed-Monitor, nicht zu den Tachos
    assert not any(i["device_mac"] == uc.GW and i["port_idx"] is None for i in lan["items"])
    og = items[(uc.SW_OG, None)]
    assert og["is_uplink"] and og["link_mbps"] == 1000
    assert og["rx_bps"] == pytest.approx(40e6, rel=0.01) and og["level"] == "ok"
    assert og["utilization_pct"] == pytest.approx(4.0, abs=0.2)
    alle = api.json("/api/v2/lan/throughput?range=1h&scope=all")
    ports = {(i["device_mac"], i["port_idx"]) for i in alle["items"]}
    assert (uc.SW_EG, 3) in ports and (uc.SW_OG, 6) in ports
    assert (uc.SW_EG, 5) not in ports            # Port ohne Link
    dev = api.json(f"/api/v2/lan/throughput/{uc.SW_OG}?range=1h")
    validate("LanThroughputOut", dev)
    assert {i["device_mac"] for i in dev["items"]} == {uc.SW_OG}


def test_05_bruecke_prometheus(stack):
    st = stack.api.json("/api/v2/bridge/status")
    assert st["enabled"] and st["prom_configured"] and st["webhook_token_set"]
    assert st["prometheus"]["wan"] == "WAN1" and st["prometheus"]["last_error"] is None
    w = st["wan_context"]
    assert w["source"] == "speed_monitor" and w["up"] is True
    assert w["down_bps"] == pytest.approx(940e6) and w["latency_ms"] == pytest.approx(9.8)
    assert w["jitter_ms"] == pytest.approx(1.7)
    ov = stack.api.json("/api/v2/overview")
    internet = next(a for a in ov["areas"] if a["area"] == "internet")
    assert internet["level"] == "ok", internet


# --------------------------------------------------------------------------- 2. Störung

@pytest.fixture(scope="module")
def stoerung(stack):
    """Störung einspielen und warten, bis Ereignisse, ein Störungsfall und Meldungen da sind."""
    t0 = time.time()
    stack.ctrl.set_scenario({"name": "stoerung"})
    write_ping_file(stack.tmp, PING_STOERUNG)
    api = stack.api

    def cats():
        evs = api.json("/api/v2/events?range=1h&limit=2000")
        return {e["category"] for e in evs if e["ts"] >= t0 - 1}

    need = {"lan_saturation", "wifi_congestion", "wifi_roaming", "new_device", "packet_loss", "controller_log",
            "controller_alarm"}
    wait_until(lambda: need <= cats(), 50, 1, what=f"Ereignisse {need}")
    inc = wait_until(lambda: api.json("/api/v2/incidents?range=1h&status=open")["items"], 45, 1,
                     what="offener Störungsfall")
    return {"t0": t0, "incidents": inc}


def test_10_ereignisse_der_stoerung(stack, stoerung):
    evs = stack.api.json("/api/v2/events?range=1h&limit=2000")
    for e in evs[:50]:
        validate("EventWithRelatedOut", e)
        assert e["severity"] in SEVERITIES
    new = [e for e in evs if e["ts"] >= stoerung["t0"] - 1]
    by_cat: dict[str, list] = {}
    for e in new:
        by_cat.setdefault(e["category"], []).append(e)

    # Link-Geschwindigkeit fällt 1000 -> 100 (Kategorie port_errors oder - nach P10-A - port_speed)
    speed = [e for e in by_cat.get("port_errors", []) + by_cat.get("port_speed", [])
             if "Geschwindigkeit" in e["message"]]
    assert speed, sorted(by_cat)
    assert any("1000" in e["message"] and "100" in e["message"] for e in speed)
    # CRC-/Fehler-Zuwachs am Port 6 des Switch 1.OG
    crc = [e for e in by_cat.get("port_errors", []) if "Fehler" in e["message"] and e["device_name"] == "Switch 1.OG"]
    assert crc, [e["message"] for e in by_cat.get("port_errors", [])]
    sat = by_cat["lan_saturation"]
    assert any(e["device_name"] == "Switch 1.OG" and e["severity"] == "critical" for e in sat), sat
    cong = by_cat["wifi_congestion"]
    assert any(e["device_name"] == "AP 1.OG" and "92" in e["message"] for e in cong)
    roam = [e for e in by_cat["wifi_roaming"] if e["device_name"] == "Handy-Marc"]
    assert roam and "AP EG" in roam[0]["message"] and "AP 1.OG" in roam[0]["message"]
    assert any("Unbekanntes-Tablet" in e["message"] for e in by_cat["new_device"])
    loss = [e for e in by_cat["packet_loss"] if e["source"] == "agent"]
    assert {e["device_name"] for e in loss} >= {"PC-Buero", "PC-Wohnzimmer"}
    assert any(e["severity"] == "critical" and "192.0.2.1" in e["message"] for e in loss)  # unerreichbar


def test_11_diagnose_und_stoerungsfall(stack, stoerung):
    api = stack.api
    lst = api.json("/api/v2/incidents?range=1h")
    validate("IncidentListOut", lst)
    assert lst["total"] == len(lst["items"]) >= 1
    rules = {i["cause_rule"] for i in lst["items"]}
    expected = {"uplink_saturated", "wifi_congestion_ap", "port_errors", "common_segment", "single_device"}
    assert rules & expected, rules

    ov = api.json("/api/v2/overview")
    validate("OverviewOut", ov)
    diag = ov["diagnosis"]
    assert diag["level"] in ("warning", "critical")
    assert diag["text"].startswith(("Wahrscheinlich", "Möglicherweise")), diag["text"]
    assert diag["incident_id"] is not None and diag["evidence"]
    assert {e["kind"] for e in diag["evidence"]} <= {"event", "metric", "traceroute", "rule"}
    areas = {a["area"]: a for a in ov["areas"]}
    assert areas["lan"]["level"] in ("warning", "critical")
    assert areas["wlan"]["level"] in ("warning", "critical")
    assert ov["open_incidents"]
    for f in ov["floors"]:
        assert f["level"] in LEVELS

    detail = api.json(f"/api/v2/incidents/{diag['incident_id']}")
    validate("IncidentDetailOut", detail)
    assert detail["status"] == "open" and detail["events"]
    assert detail["event_count"] >= 1
    assert api.get("/api/v2/incidents/999999").status_code == 404

    hh = api.json("/api/v2/home-health")
    validate("HomeHealthOut", hh)
    assert hh["level"] in ("warning", "critical") and hh["open_incidents"] >= 1
    assert len(hh["reasons"]) <= 6 and len(hh["incidents"]) <= 5


def test_12_tachos_in_der_stoerung(stack, stoerung):
    lan = stack.api.json("/api/v2/lan/throughput?range=1h")
    og = next(i for i in lan["items"] if i["device_mac"] == uc.SW_OG and i["port_idx"] is None)
    assert og["link_mbps"] == 100
    assert og["utilization_pct"] == pytest.approx(95.5, abs=0.5) and og["level"] == "critical"
    assert len(og["history"]) >= 2 and len(og["history"]) <= 120
    topo = stack.api.json("/api/v2/topology")
    node = next(n for n in topo["nodes"] if n["id"] == uc.SW_OG)
    assert node["utilization_pct"] == pytest.approx(95.5, abs=0.5), node


def test_13_benachrichtigungen(stack, stoerung):
    sink = stack.sink
    wait_until(lambda: sink.by_kind("ntfy") and sink.by_kind("gotify") and sink.by_kind("webhook"), 30,
               what="ntfy/Gotify/Webhook")
    ntfy = sink.by_kind("ntfy")[0]
    assert ntfy["path"] == "/ntfy/" and ntfy["json"]["topic"] == "nc-e2e"
    assert ntfy["headers"]["authorization"] == "Bearer ntfy-geheim"
    assert ntfy["json"]["priority"] in (3, 4, 5)
    got = sink.by_kind("gotify")[0]
    assert got["headers"]["x-gotify-key"] == "gotify-app-token" and got["json"]["title"]
    hooks = [r["json"] for r in sink.by_kind("webhook")]
    for h in hooks:
        assert {"title", "message", "level", "source", "kind", "incident_id", "events"} <= set(h)
        assert h["source"] == "nightmarecatcher" and h["level"] in SEVERITIES
    # Störungsfall wird als Fall gemeldet
    wait_until(lambda: any(r["json"].get("incident_id") for r in sink.by_kind("webhook")), 40,
               what="Meldung zu einem Störungsfall")
    mail = wait_until(lambda: stack.smtp.mails, 20, what="Mail")[0]
    assert mail["to"] == ["<admin@example.org>"] and mail["auth_user"] == "nc@example.org"
    assert mail["subject"].startswith("NightmareCatcher:")
    wait_until(lambda: "nc-e2e/notification" in stack.mqtt.topics(), 30, what="MQTT-Meldung")
    note = stack.mqtt.payloads("nc-e2e/notification")[0]
    assert note["source"] == "nightmarecatcher"
    # Zustand/Discovery gehen im 60-s-Takt raus; sofort per Admin-Endpunkt anstoßen
    r = stack.api.post("/api/v2/notify/mqtt/publish", json={})
    assert r.status_code == 200 and r.json()["success"], r.text
    topics = stack.mqtt.topics()
    assert "nc-e2e/availability" in topics and "nc-e2e/state" in topics
    assert any(t.startswith("homeassistant/") and t.endswith("/config") for t in topics)
    state = stack.mqtt.payloads("nc-e2e/state")[-1]
    assert state["open_incidents"] >= 1, state
    # Test-Nachricht über einen Kanal (Einstellungen-Seite „Testen“)
    r = stack.api.post("/api/v2/notify/test", json={"channel": "gotify"})
    assert r.json()["success"], r.text
    assert any(g["json"]["title"] == "Test-Benachrichtigung" for g in sink.by_kind("gotify"))
    log = stack.api.json("/api/v2/notify/log")
    sent = {e.get("channel") for e in log if e.get("status") == "sent"}
    assert {"ntfy", "gotify", "webhook", "mail", "mqtt"} <= sent, log[:10]


def test_14_marker_traceroute(stack, stoerung):
    api = stack.api
    t0 = time.time()
    r = api.post("/api/v2/mark", json={"note": "Videocall hängt", "device_name": "PC-Buero"})
    assert r.status_code == 200, r.text
    mark = r.json()
    validate("MarkOut", mark)
    assert mark["status"] == "ok" and mark["event_id"] and mark["incident_id"]
    ev = next(e for e in api.json("/api/v2/events?range=1h&category=user_marker") if e["id"] == mark["event_id"])
    assert ev["device_name"] == "PC-Buero" and "Videocall" in ev["message"]

    if mark.get("commands"):
        # Marker hat Aufträge angelegt -> Agent holt sie mit dem nächsten Report ab und antwortet
        trace = wait_until(lambda: [t for t in api.json("/api/v2/traceroutes?range=1h&device=PC-Buero")
                                    if t["trigger"] == "command" and t["ts"] >= t0 - 1], 30,
                           what="Traceroute auf Marker-Auftrag")[0]
        validate("TracerouteOut", trace)
        assert trace["hops"][0]["ip"] == "192.168.1.1"
    # Unabhängig davon: Auftrag direkt anlegen (Befehlskanal) und Antwort des Agenten prüfen
    cid = api.post("/api/v2/agent/commands", json={"device_name": "PC-Wohnzimmer", "kind": "traceroute",
                                                   "payload": {"target": "198.51.100.20", "trigger": "mark"}}).json()["id"]
    trace = wait_until(lambda: [t for t in api.json("/api/v2/traceroutes?range=1h&device=PC-Wohnzimmer")
                                if t["trigger"] == "command" and t["target"] == "198.51.100.20"], 30,
                       what="Traceroute auf Auftrag")[0]
    validate("TracerouteOut", trace)
    assert [h["hop"] for h in trace["hops"]] == [1, 2, 3, 4]
    assert trace["hops"][1]["ip"] is None and trace["hops"][1]["rtt_ms"] == [None, None, None]
    assert trace["hops"][3]["ip"] == "198.51.100.20"
    # erledigt: wird nicht erneut ausgeliefert
    assert all(c["id"] != cid for c in api.json("/api/v2/agent/commands?device=PC-Wohnzimmer")["commands"])
    # Auffälligkeits-Traceroute des Agenten mit Verlust (PC-Buero, Internet-1)
    wait_until(lambda: [t for t in api.json("/api/v2/traceroutes?range=1h&device=PC-Buero")
                        if t["trigger"] == "anomaly"], 20, what="Auffälligkeits-Traceroute")
    # measure_now
    cid2 = api.post("/api/v2/agent/commands", json={"device_name": "PC-Buero", "kind": "measure_now",
                                                    "payload": {}}).json()["id"]
    wait_until(lambda: "Auftrag #%d: sofort messen" % cid2 in stack.agent1.log(), 20, what="measure_now am Agenten")


def test_15_bruecke_webhook_ausfall_und_ende(stack, stoerung):
    api = stack.api
    # falsches Token
    bad = speed_monitor.send_webhook(stack.url, "falsch", title="WAN1 ausgefallen", message="x")
    assert bad.status_code == 401
    r = speed_monitor.send_webhook(stack.url, BRIDGE_TOKEN, title="WAN1 ausgefallen",
                                   message="WAN1 ist offline, Umschaltung auf WAN2", level="critical",
                                   content={"up": False, "down_mbps": 0})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    stack.mon.wan1_up = False
    ev = wait_until(lambda: [e for e in api.json("/api/v2/events?range=1h&category=bridge_alert")
                             if "ausgefallen" in e["message"] or "ausgefallen" in str(e.get("detail"))], 10,
                    what="bridge_alert")[0]
    assert ev["severity"] == "critical" and ev["source"] == "bridge"
    st = api.json("/api/v2/bridge/status")
    assert st["wan_context"]["up"] is False, st["wan_context"]
    # Heimnetz-Ampel zählt die eigene WAN-Störung des Speed-Monitors nicht mit
    hh = api.json("/api/v2/home-health")
    assert not any("WAN1" in r or "ausgefallen" in r for r in hh["reasons"]), hh["reasons"]
    # Ende per Query-Token
    r = speed_monitor.send_webhook(stack.url, BRIDGE_TOKEN, title="WAN1 wieder online", message="WAN1 restored",
                                   level="info", content={"up": True}, via="query")
    assert r.status_code == 200
    stack.mon.wan1_up = True
    wait_until(lambda: api.json("/api/v2/bridge/status")["wan_context"]["up"] is True, 10, what="WAN wieder oben")
    # Body ist kein Objekt -> 422
    import httpx
    r = httpx.post(f"{stack.url}/api/v2/bridge/webhook", content=b"[1,2]", trust_env=False,
                   headers={"X-NC-Token": BRIDGE_TOKEN, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_16_muster_und_latenz(stack, stoerung):
    api = stack.api
    pat = api.json("/api/v2/patterns?range=24h")
    validate("PatternsOut", pat)
    assert len(pat["heatmap"]["cells"]) == 7 and all(len(row) == 24 for row in pat["heatmap"]["cells"])
    assert pat["heatmap"]["total"] >= 1
    dist = api.json("/api/v2/latency/distribution?device=PC-Buero&range=1h")
    validate("LatencyDistributionOut", dist)
    assert dist["count"] > 0 and dist["p50_ms"] is not None
    assert api.get("/api/v2/patterns?range=2y").status_code == 422
    # Client-Detail des roamenden Handys
    det = api.json(f"/api/v2/clients/{uc.PHONE_MAC}?range=1h")
    validate("ClientDetailOut", det)
    assert det["client"]["ap_mac"] == uc.AP_OG


def test_17_basis_endpunkte_und_dauerping(stack, stoerung):
    """Verbliebene Basis-Pfade; Dauerping/Geräte-Wächter über den Marker-Schnappschuss
    (die v1-Lesepfade /api/status, /api/server-pings usw. sind seit b9d3b90 entfernt)."""
    api = stack.api
    assert api.json("/api/ping")["status"] == "ok"
    validate("HealthSummaryOut", api.json("/api/health-summary"))
    for gone in ("/api/status", "/api/server-pings", "/api/events"):
        assert api.get(gone).status_code in (404, 410), gone
    marker = api.json("/api/v2/events?range=1h&category=user_marker")[0]
    pings = marker["detail"]["server_pings"]
    assert {"Gateway", "Internet", "Attrappen-Dienst"} <= set(pings), pings
    assert pings["Gateway"]["rtt"] is not None and pings["Gateway"]["loss_percent"] == 0
    assert pings["Attrappen-Dienst"]["rtt"] is not None   # TCP-Dienst-Check (echter Socket)
    evs = api.json("/api/v2/events?range=1h&category=watch_timeout,ping_timeout")
    assert not evs, evs
    validate("VersionOut", api.json("/api/version"))
    validate("CategoriesOut", api.json("/api/v2/meta/categories"))


# --------------------------------------------------------------------------- 3. Screenshots

def test_30_screenshots(stack, stoerung):
    if not node_playwright_available():
        pytest.skip("Node/Playwright nicht verfügbar")
    out = SCREENSHOT_DIR
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        pytest.skip(f"Screenshot-Ordner nicht beschreibbar: {e}")
    inc_id = stack.api.json("/api/v2/overview")["diagnosis"]["incident_id"]
    script = Path(__file__).with_name("screenshots.cjs")
    # Lokale Sitzung (P11) als Cookie für den Browser
    env = dict(os.environ, NC_SESSION=stack.api.http.headers["X-NC-Session"])
    r = subprocess.run(["node", str(script), stack.url, str(out), str(inc_id or ""), uc.AGENT1_MAC],
                       capture_output=True, text=True, timeout=180, cwd=str(ROOT), env=env)
    print(r.stdout[-4000:])
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    assert "Konsolenfehler: 0" in r.stdout, r.stdout[-3000:]


def test_40_rueckfall_integration_api(stack, stoerung):
    """Alte API fällt aus (Login abgelehnt) -> Abruf über die Integration API (X-API-KEY)."""
    stack.ctrl.set_scenario({"legacy_down": True})
    wait_until(lambda: stack.api.json("/api/v2/lan/throughput")["source"] == "integration", 30,
               what="Rückfall auf Integration API")
    st = stack.ctrl.state()
    assert st["requests"].get("/proxy/network/integration/v1/sites/site-1/devices", 0) >= 1
    lan = stack.api.json("/api/v2/lan/throughput")
    og = next(i for i in lan["items"] if i["device_mac"] == uc.SW_OG and i["port_idx"] is None)
    assert og["rx_bps"] == pytest.approx(95.5e6, rel=0.02)
    devs = stack.api.json("/api/v2/unifi/devices")
    assert len(devs) == 5


def test_99_prozesse_gesund(stack):
    """Kein Absturz, keine Tracebacks in den Logs von Server und Agenten."""
    for p in (stack.server, stack.agent1, stack.agent2):
        assert p.alive(), f"{p.name} beendet:\n{p.log()[-3000:]}"
        log = p.log()
        assert "Traceback" not in log, f"{p.name}:\n{log[-4000:]}"
