"""P2: Collectors (Durchsatz, Clients, Ports, Topologie) und Haupt-Loop gegen simulierten Controller."""
import asyncio

import p2_fake_unifi as fake


def _s(**over):
    from nc.settings import store
    return {**store.get_all(mask_secrets=False), **over}


def _events(category=None):
    from nc.db import repo_events
    evs = repo_events.since(0)
    return [e for e in evs if category is None or e["category"] == category]


# --------------------------------------------------------------------------- Durchsatz

def test_collect_bits_skips_wan_and_down_ports(nc_db):
    from nc.collectors import lan_throughput
    samples = {(x["device_mac"], x["port_idx"]): x for x in lan_throughput.collect(fake.legacy_devices())}
    assert (fake.GW, None) not in samples and (fake.GW, 9) not in samples      # Internetleitung
    assert samples[(fake.GW, 1)]["tx_bps"] == 125_000_000
    sw_up = samples[(fake.SW_EG, None)]
    assert sw_up["rx_bps"] == 125_000_000 and sw_up["tx_bps"] == 18_000_000 and sw_up["link_mbps"] == 1000
    assert (fake.SW_EG, 4) not in samples                                        # Port ohne Link
    assert samples[(fake.SW_EG, 3)]["tx_bps"] == 8_000_000
    assert lan_throughput.port_meta[(fake.SW_EG, 3)]["port_name"] == "NAS"
    assert lan_throughput.port_meta[(fake.SW_EG, 1)]["is_uplink"] is True


def test_saturation_needs_two_polls_and_respects_cooldown(nc_db):
    from nc.collectors import lan_throughput
    from nc.db import repo_lan_throughput
    s = _s()
    busy = fake.legacy_devices(sw_uplink_rx=112_500_000)                         # 900 Mbit/s = 90 %
    lan_throughput.process(busy, s, 1000.0, "legacy")
    assert _events("lan_saturation") == []
    lan_throughput.process(busy, s, 1030.0, "legacy")
    lan_throughput.process(busy, s, 1060.0, "legacy")                           # Cooldown
    evs = _events("lan_saturation")
    # Uplink des Switches und sein Uplink-Port (is_uplink) - je einmal
    assert len(evs) == 2 and all(e["severity"] == "critical" for e in evs)
    assert any("Uplink von 'Switch EG' zu 90 %" in e["message"] for e in evs)
    assert lan_throughput.status == {"source": "legacy", "ts": 1060.0}
    assert len(repo_lan_throughput.latest(uplinks_only=True)) == 2               # Switch + AP


def test_saturation_resets_and_ignores_client_ports(nc_db):
    from nc.collectors import lan_throughput
    s = _s()
    nas_full = fake.legacy_devices(sw_port3_tx=125_000_000)                     # NAS-Port 100 %
    for t in (1.0, 2.0, 3.0):
        lan_throughput.process(nas_full, s, t, "legacy")
    assert _events("lan_saturation") == []                                       # Endgeräte-Port: nur Daten
    busy, idle = fake.legacy_devices(sw_uplink_rx=100_000_000), fake.legacy_devices()
    lan_throughput.process(busy, s, 10.0, "legacy")
    lan_throughput.process(idle, s, 11.0, "legacy")
    lan_throughput.process(busy, s, 12.0, "legacy")
    assert _events("lan_saturation") == []


def test_throughput_switch_off(nc_db):
    from nc.collectors import lan_throughput
    from nc.db import repo_lan_throughput
    assert lan_throughput.process(fake.legacy_devices(), _s(monitor_lan_throughput=False), 1.0, "legacy") == 0
    assert repo_lan_throughput.latest() == []


# --------------------------------------------------------------------------- Ports

def test_infra_port_down_and_speed_drop(nc_db):
    from nc.collectors import unifi_devices
    s = _s()
    devs = fake.legacy_devices()
    unifi_devices.process_devices(devs, s, 1.0)
    sw = devs[1]
    sw["port_table"][3] = dict(sw["port_table"][3], speed=100)                  # Port 5 (AP) 1000 -> 100
    sw["port_table"][1] = dict(sw["port_table"][1], up=False)                   # NAS-Port getrennt
    unifi_devices.process_devices(devs, s, 2.0)
    assert _events("port_errors") == []
    speed = _events("port_speed")
    assert [e["message"] for e in speed] == [
        "Port 5 an 'Switch EG': Link-Geschwindigkeit gefallen von 1000 auf 100 Mbit/s - häufig Kabel oder Stecker defekt"]
    from nc.db import repo_events
    assert repo_events.get(speed[0]["id"])["detail"] == {"port_idx": 5, "from_mbps": 1000.0, "to_mbps": 100.0, "uplink": False}
    assert len(_events("port_speed")) == 1
    assert _events("port_down") == []                                            # NAS = Endgerät
    sw["port_table"][3] = dict(sw["port_table"][3], up=False)
    unifi_devices.process_devices(devs, s, 3.0)
    downs = _events("port_down")
    assert len(downs) == 1 and "Port 5 an 'Switch EG' getrennt" in downs[0]["message"]


# --------------------------------------------------------------------------- Clients, Topologie

def test_clients_seed_silently_then_new_device(nc_db):
    from nc.collectors import unifi_clients
    from nc.db import repo_clients
    s = _s()
    names = {fake.AP_OG: "AP 1.OG", fake.SW_EG: "Switch EG"}
    assert len(unifi_clients.process_clients(fake.legacy_clients(), names, s, 100.0)) == 2
    assert _events("new_device") == []
    nas = repo_clients.get("66:55:44:33:22:11")
    assert nas["switch_mac"] == fake.SW_EG and nas["switch_port"] == 3 and nas["is_wired"] is True
    nb = repo_clients.get("11:22:33:44:55:66")
    assert nb["ap_mac"] == fake.AP_OG and nb["name"] == "Notebook-Marc"
    new = fake.legacy_clients() + [{"mac": "AA:00:00:00:00:99", "hostname": "Unbekannt", "ip": "192.168.1.99",
                                    "is_wired": True, "sw_mac": fake.SW_EG, "sw_port": 7}]
    assert unifi_clients.process_clients(new, names, s, 200.0) == ["aa:00:00:00:00:99"]
    evs = _events("new_device")
    assert len(evs) == 1 and evs[0]["severity"] == "warning"
    assert "'Unbekannt'" in evs[0]["message"] and "an 'Switch EG' Port 7" in evs[0]["message"]
    unifi_clients.process_clients(new, names, _s(monitor_new_devices=False), 300.0)
    assert len(_events("new_device")) == 1


def test_new_device_switch_off(nc_db):
    from nc.collectors import unifi_clients
    s = _s(monitor_new_devices=False)
    unifi_clients.process_clients([], {}, s, 1.0)
    unifi_clients.process_clients(fake.legacy_clients(), {}, s, 2.0)
    assert _events("new_device") == []


def test_agent_name_wins_and_samples_throttled(nc_db):
    from nc.collectors import unifi_clients
    from nc.db import repo_clients
    repo_clients.upsert("11:22:33:44:55:66", 1.0, name="Marc-Laptop")          # Agent war zuerst da
    s = _s()
    for t in (100.0, 130.0, 170.0):
        unifi_clients.process_clients(fake.legacy_clients(), {}, s, t)
    assert repo_clients.get("11:22:33:44:55:66")["name"] == "Marc-Laptop"
    smp = repo_clients.samples("11:22:33:44:55:66", 0)
    assert [x["ts"] for x in smp] == [100.0, 170.0]
    assert smp[0]["rssi"] == -61 and smp[0]["band"] == "2.4" and smp[0]["tx_rate_mbps"] == 144.0
    assert smp[0]["source"] == "unifi" and smp[0]["bssid"] == "aa:bb:cc:dd:ee:10"
    assert repo_clients.samples("66:55:44:33:22:11", 0) == []                   # kabelgebunden


def test_rssi_and_band_helpers():
    from nc.collectors.unifi_clients import band_of, rssi_dbm
    assert rssi_dbm({"signal": -70}) == -70
    assert rssi_dbm({"rssi": 30}) == -65
    assert rssi_dbm({}) is None
    assert band_of({"radio": "na"}) == "5" and band_of({"channel": 36}) == "5" and band_of({}) is None


def test_topology_links(nc_db):
    from nc.collectors import unifi_clients
    from nc.db import repo_topology
    unifi_clients.update_topology(fake.legacy_devices(), fake.legacy_clients(), 1.0)
    links = {l["child_mac"]: (l["parent_mac"], l["port"]) for l in repo_topology.all_links()}
    assert links[fake.GW] == (None, None)
    assert links[fake.SW_EG] == (fake.GW, 1)
    assert links[fake.AP_OG] == (fake.SW_EG, 5)
    assert links["11:22:33:44:55:66"] == (fake.AP_OG, None)
    assert links["66:55:44:33:22:11"] == (fake.SW_EG, 3)
    unifi_clients.update_topology(fake.legacy_devices(), fake.legacy_clients(), 2.0)   # unverändert: kein Schreiben
    assert {l["ts"] for l in repo_topology.all_links()} == {1.0}


# --------------------------------------------------------------------------- Haupt-Loop

def test_poll_once_legacy_end_to_end(nc_db):
    from nc.collectors import unifi_poll
    from nc.core import state
    from nc.db import repo_clients, repo_lan_throughput, repo_topology, repo_unifi, repo_wan_context
    lc = fake.legacy_client()
    snap = asyncio.run(unifi_poll.poll_once(_s(), lc, None))
    asyncio.run(lc.close())
    assert snap.source == "legacy" and unifi_poll.STATUS["source"] == "legacy" and unifi_poll.STATUS["ok_ts"]
    assert {d["device_mac"] for d in repo_unifi.latest_devices()} == {fake.GW, fake.SW_EG, fake.AP_OG}
    assert len(repo_clients.list_all()) == 2
    assert len(repo_topology.all_links()) == 5
    assert len(repo_lan_throughput.latest()) == 6      # Uplinks Switch + AP, GW LAN 1, Switch-Ports 1, 3, 5
    assert repo_wan_context.latest("unifi_gateway")["latency_ms"] == 9
    assert state.gateway_health["cpu"] == 12.0


def test_poll_once_integration_fallback(nc_db):
    from nc.collectors import lan_throughput, unifi_poll
    from nc.core import state
    from nc.db import repo_clients, repo_lan_throughput, repo_unifi
    lc, ic = fake.legacy_client(login_status=401), fake.integration_client()
    snap = asyncio.run(unifi_poll.poll_once(_s(), lc, ic))
    asyncio.run(lc.close()); asyncio.run(ic.close())
    assert snap.source == "integration" and lan_throughput.status["source"] == "integration"
    devs = {d["device_mac"]: d for d in repo_unifi.latest_devices()}
    assert devs[fake.AP_OG]["state"] == 0
    assert state.gateway_health["cpu"] == 95.0
    cats = {e["category"] for e in _events()}
    assert {"device_offline", "gateway_load"} <= cats
    rows = repo_lan_throughput.latest()
    assert [(r["device_mac"], r["port_idx"], r["rx_bps"]) for r in rows] == [(fake.SW_EG, None, 125_000_000)]
    assert {c["name"] for c in repo_clients.list_all()} == {"TV-Box", "Drucker"}


def test_poll_status_when_nothing_works(nc_db):
    from nc.collectors import unifi_poll
    from nc.db import repo_unifi
    lc = fake.legacy_client(login_status=401)
    asyncio.run(unifi_poll.poll_once(_s(), lc, None))
    asyncio.run(lc.close())
    assert unifi_poll.STATUS["source"] == "none" and "abgelehnt" in unifi_poll.STATUS["error"]
    assert repo_unifi.latest_devices() == []


def test_failing_detector_does_not_stop_others(nc_db, monkeypatch):
    from nc.collectors import unifi_clients, unifi_poll
    from nc.db import repo_lan_throughput
    from nc.unifi.adapter import Snapshot

    def boom(*a, **k):
        raise RuntimeError("kaputt")
    monkeypatch.setattr(unifi_clients, "process_clients", boom)
    snap = Snapshot(source="legacy", devices=fake.legacy_devices(), clients=fake.legacy_clients())
    unifi_poll.process_snapshot(snap, _s(), 1.0)
    assert repo_lan_throughput.latest()


def test_only_one_unifi_loop_registered(nc_app):
    from nc.core.registry import REGISTRY
    info = REGISTRY.loops["unifi_poll"]
    assert info.module == "nc.collectors.unifi_poll"
