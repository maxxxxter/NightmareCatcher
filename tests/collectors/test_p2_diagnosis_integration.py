"""Integrationscheck: echte P2-Collector-Ereignisse fließen in die Diagnose-Regeln (P3).

Die Regeln lesen Detail-Felder der Ereignisse (``cu_total``, ``satisfaction``,
``radio``/``band``, ``port_idx``). Hier werden die Ereignisse nicht von Hand
gebaut, sondern von den Collectors aus simulierten Controller-Daten erzeugt.
"""
import copy
import time

import p2_fake_unifi as fake


def _s(**over):
    from nc.settings import store
    return {**store.get_all(mask_secrets=False), **over}


def _real_radio_ap(cu_5ghz=88, sat_24ghz=30):
    """AP wie die alte API ihn liefert: name = wifi0/wifi1, radio = ng/na."""
    devs = fake.legacy_devices()
    devs[2]["radio_table_stats"] = [
        {"name": "wifi0", "radio": "ng", "channel": 6, "satisfaction": sat_24ghz, "cu_total": 30},
        {"name": "wifi1", "radio": "na", "channel": 36, "satisfaction": 97, "cu_total": cu_5ghz},
    ]
    return devs


def _snapshot(devs, clients=None):
    from nc.unifi.adapter import Snapshot
    return Snapshot(source="legacy", devices=devs, clients=clients if clients is not None else fake.legacy_clients(),
                    health=[{"subsystem": "www", "latency": 9, "status": "ok"}, {"subsystem": "wan", "status": "ok"}],
                    events=[], alarms=[])


def _troubled_agent(name, now):
    """Agent mit Paketverlust zu beiden Zielen (gilt als betroffen)."""
    from nc.db import repo_measurements
    for label, ip in (("Gateway", "192.168.1.1"), ("Internet", "1.1.1.1")):
        repo_measurements.insert(now, name, "1.OG", label, ip, 10, 7, 30.0, 20.0, 2.0, "wlan", None, 36,
                                 -60, "5", None, None)


def _findings():
    from nc.diagnosis.rules import evaluate
    from nc.diagnosis.snapshot import build
    return {f.cause_rule: f for f in evaluate(build())}


def test_wifi_events_from_collector_feed_ap_rules(nc_db):
    from nc.collectors import unifi_poll
    now = time.time()
    s = _s()
    unifi_poll.process_snapshot(_snapshot(_real_radio_ap()), s, now)
    _troubled_agent("Notebook-Marc", now)                     # hängt laut stat/sta an AP 1.OG
    found = _findings()

    cong = found["wifi_congestion_ap"]
    assert cong.title == "AP 1.OG: Kanal (5 GHz) zu 88 % ausgelastet"
    assert cong.scope["band"] == "5" and cong.scope["nodes"] == [fake.AP_OG]
    assert "Notebook-Marc" in cong.agents                      # über Topologie (Client -> AP)
    assert cong.evidence[0].value == 88

    qual = found["wifi_quality_ap"]
    assert qual.title == "AP 1.OG: WLAN-Qualität (2,4 GHz) nur 30 %"
    assert qual.scope["band"] == "2.4"


def test_wifi_event_text_names_band(nc_db):
    from nc.collectors import unifi_poll
    from nc.db import repo_events
    unifi_poll.process_snapshot(_snapshot(_real_radio_ap()), _s(), time.time())
    evs = [repo_events.get(e["id"]) for e in repo_events.since(0) if e["category"] == "wifi_congestion"]
    assert len(evs) == 1
    assert evs[0]["message"] == "WLAN-Funk 5 GHz an 'AP 1.OG': Kanalauslastung 88%"
    assert evs[0]["detail"] == {"radio": "na", "radio_name": "wifi1", "band": "5", "cu_total": 88}


def test_port_events_from_collector_feed_port_rule(nc_db):
    from nc.collectors import unifi_poll
    now = time.time()
    s = _s()
    devs = fake.legacy_devices()
    unifi_poll.process_snapshot(_snapshot(devs), s, now - 30)
    devs2 = copy.deepcopy(devs)
    devs2[1]["port_table"][3]["speed"] = 100                  # Port 5 (AP 1.OG): 1000 -> 100
    unifi_poll.process_snapshot(_snapshot(devs2), s, now)
    _troubled_agent("Notebook-Marc", now)
    f = _findings()["port_errors"]
    assert f.scope["ports"] == [5] and f.scope["nodes"] == [fake.SW_EG]
    assert f.title == "Switch EG Port 5: Link-Geschwindigkeit gefallen (Kabel prüfen)"
    assert "Notebook-Marc" in f.agents                         # AP hängt an Port 5, Agent am AP


def test_port_errors_and_speed_together(nc_db):
    from nc.collectors import unifi_poll
    now = time.time()
    s = _s()
    devs = fake.legacy_devices()
    for p in devs[1]["port_table"]:
        p.update(rx_errors=0, tx_errors=0, rx_dropped=0, tx_dropped=0)
    unifi_poll.process_snapshot(_snapshot(devs), s, now - 30)
    devs2 = copy.deepcopy(devs)
    devs2[1]["port_table"][3]["speed"] = 100
    devs2[1]["port_table"][1]["rx_errors"] = 500               # Port 3 (NAS): Fehler
    unifi_poll.process_snapshot(_snapshot(devs2), s, now)
    f = _findings()["port_errors"]
    assert f.scope["ports"] == [3, 5] and f.title == "Switch EG Port 3, 5: Übertragungsfehler"


def test_roaming_pingpong_from_collector(nc_db):
    from nc.collectors import unifi_poll
    now = time.time()
    s = _s()
    devs = fake.legacy_devices()
    devs.append({"mac": "aa:bb:cc:dd:ee:02", "name": "AP EG", "type": "uap", "state": 1})
    for i in range(6):
        ap = fake.AP_OG if i % 2 == 0 else "aa:bb:cc:dd:ee:02"
        clients = [dict(fake.legacy_clients()[0], ap_mac=ap)]
        unifi_poll.process_snapshot(_snapshot(devs, clients), s, now - 300 + i * 50)
    f = _findings()["roaming_pingpong"]
    assert f.affected == ["Notebook-Marc"]
    assert any("'AP 1.OG'" in e.text or "'AP EG'" in e.text for e in f.evidence)


def test_device_offline_and_gateway_from_collector(nc_db):
    from nc.collectors import unifi_poll
    now = time.time()
    s = _s()
    devs = fake.legacy_devices(ap_state=0)
    devs[0]["system-stats"] = {"cpu": "97", "mem": "40"}
    unifi_poll.process_snapshot(_snapshot(devs), s, now)
    found = _findings()
    assert "device_offline" in found and fake.AP_OG in found["device_offline"].scope.get("nodes", [])
