"""P2: Endpunkte /api/v2/lan/throughput (Vertrag LanThroughputOut)."""
import time

import p2_fake_unifi as fake


def _fill(now, devices=None):
    from nc.collectors import lan_throughput, unifi_devices
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    devices = devices or fake.legacy_devices()
    unifi_devices.process_devices(devices, s, now)
    lan_throughput.process(devices, s, now, "legacy")


def test_empty_returns_source_none(clients):
    remote, _ = clients
    r = remote.get("/api/v2/lan/throughput")
    assert r.status_code == 200
    assert r.json()["source"] == "none" and r.json()["items"] == []


def test_uplinks_scope_levels_and_history(clients):
    remote, _ = clients
    now = time.time()
    _fill(now - 60)
    _fill(now, fake.legacy_devices(sw_uplink_rx=100_000_000))                   # 800 Mbit/s = 80 %
    body = remote.get("/api/v2/lan/throughput?range=1h").json()
    assert body["source"] == "legacy"
    items = body["items"]
    assert [(i["device_name"], i["port_idx"]) for i in items] == [("AP 1.OG", None), ("Switch EG", None)]
    sw = items[1]
    assert sw["device_type"] == "usw" and sw["floor"] == "EG" and sw["is_uplink"] and sw["port_name"] == "Uplink"
    assert sw["rx_bps"] == 800_000_000 and sw["utilization_pct"] == 80.0 and sw["level"] == "warning"
    assert [p["rx_bps"] for p in sw["history"]] == [125_000_000, 800_000_000]
    assert items[0]["floor"] == "1.OG" and items[0]["level"] == "ok"


def test_scope_all_and_device_endpoint(clients):
    remote, _ = clients
    _fill(time.time())
    allitems = remote.get("/api/v2/lan/throughput?scope=all").json()["items"]
    keys = [(i["device_mac"], i["port_idx"]) for i in allitems]
    assert (fake.GW, 1) in keys and (fake.SW_EG, 3) in keys and (fake.SW_EG, 4) not in keys
    gw = next(i for i in allitems if i["device_mac"] == fake.GW)
    assert gw["device_type"] == "ugw" and gw["port_name"] == "LAN 1" and gw["is_uplink"] is False

    dev = remote.get(f"/api/v2/lan/throughput/{fake.SW_EG.upper()}?range=5m").json()["items"]
    assert [i["port_idx"] for i in dev] == [None, 1, 3, 5]
    assert dev[2]["port_name"] == "NAS" and dev[2]["tx_bps"] == 8_000_000
    assert remote.get("/api/v2/lan/throughput/00:00:00:00:00:00").status_code == 404
    assert remote.get("/api/v2/lan/throughput?range=2d").status_code == 422
    assert remote.get("/api/v2/lan/throughput?scope=foo").status_code == 422


def test_stale_values(clients):
    remote, _ = clients
    _fill(time.time() - 3600)
    items = remote.get("/api/v2/lan/throughput?scope=all").json()["items"]
    assert {i["port_idx"] for i in items} == {None}                             # alte Ports fallen weg
    assert {i["level"] for i in items} == {"unknown"}                           # Uplinks bleiben, Ampel grau


def test_no_link_speed_means_no_percent(clients):
    remote, _ = clients
    devs = fake.legacy_devices()
    devs[2]["uplink"].pop("speed")                                              # Mesh-AP ohne Link-Speed
    _fill(time.time(), devs)
    ap = next(i for i in remote.get("/api/v2/lan/throughput").json()["items"] if i["device_mac"] == fake.AP_OG)
    assert ap["link_mbps"] is None and ap["utilization_pct"] is None and ap["level"] == "unknown"
    assert ap["rx_bps"] == 31_000_000


def test_contract_route_is_served_not_501(nc_app):
    schema = nc_app.openapi()
    op = schema["paths"]["/api/v2/lan/throughput"]["get"]
    assert "501" not in op["responses"]
    assert "/api/v2/lan/throughput/{device_mac}" in schema["paths"]
