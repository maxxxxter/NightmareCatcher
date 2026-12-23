"""P2: Integration-API-Client, Normalisierung, Hybrid-Adapter (gegen simulierten Controller)."""
import asyncio

import p2_fake_unifi as fake


def run(coro):
    return asyncio.run(coro)


def test_normalize_device_and_client():
    from nc.unifi import normalize
    id_to_mac = {"d-gw": "aa:bb:cc:00:00:01", "d-sw": "aa:bb:cc:00:00:02"}
    sw = normalize.device_from_integration(fake.INT_DEVICES[1], fake.INT_DETAIL["d-sw"], fake.INT_STATS["d-sw"],
                                           id_to_mac)
    assert sw["mac"] == "aa:bb:cc:00:00:02" and sw["type"] == "usw" and sw["state"] == 1
    assert sw["uplink"]["uplink_mac"] == "aa:bb:cc:00:00:01"
    assert sw["uplink"]["rx_bytes-r"] == 125_000_000 / 8
    assert sw["system-stats"] == {"cpu": 3.0, "mem": 30.0}
    assert sw["port_table"][0] == {"port_idx": 1, "name": None, "up": True, "speed": 1000.0}
    assert sw["port_table"][1]["up"] is False
    gw = normalize.device_from_integration(fake.INT_DEVICES[0])
    assert gw["type"] == "udm"
    ap = normalize.device_from_integration(fake.INT_DEVICES[2])
    assert ap["type"] == "uap" and ap["state"] == 0
    assert normalize.norm_mac("AABBCC000001") == "aa:bb:cc:00:00:01"

    devices = {"d-ap": {"mac": "ap", "type": "uap"}, "d-sw": {"mac": "sw", "type": "usw"}}
    c1 = normalize.client_from_integration(fake.INT_CLIENTS[0], devices)
    c2 = normalize.client_from_integration(fake.INT_CLIENTS[1], devices)
    assert c1["is_wired"] is False and c1["ap_mac"] == "ap"
    assert c2["is_wired"] is True and c2["sw_mac"] == "sw" and "ap_mac" not in c2


def test_integration_client_prefix_site_pages_and_stats_fallback(monkeypatch):
    from nc.unifi import integration
    monkeypatch.setattr(integration, "PAGE_LIMIT", 2)
    calls = []
    c = fake.integration_client(prefix="/integration/v1", stats_latest=False, calls=calls)

    async def go():
        devs = await c.get_devices()
        stats = await c.get_device_stats("d-sw")
        stats2 = await c.get_device_stats("d-gw")
        await c.close()
        return devs, stats, stats2
    devs, stats, stats2 = run(go())
    assert [d["id"] for d in devs] == ["d-gw", "d-sw", "d-ap"]          # zwei Seiten
    assert c._site_id == "s-1"                                          # nach internalReference
    assert c._prefix == "/integration/v1"
    assert stats["cpuUtilizationPct"] == 3.0 and stats2["cpuUtilizationPct"] == 95.0
    assert c._stats_suffix == "/statistics"
    assert sum("/statistics/latest" in u for u in calls) == 1           # nur einmal probiert


def test_integration_client_rejected_key_blocks():
    from nc.unifi.integration import IntegrationError
    c = fake.integration_client(client_key="FALSCH")

    async def go():
        errors = []
        for _ in range(2):
            try:
                await c.get_devices()
            except IntegrationError as e:
                errors.append(str(e))
        await c.close()
        return errors
    errors = run(go())
    assert "API-Key abgelehnt" in errors[0] and "gesperrt" in errors[1]


def test_adapter_prefers_legacy():
    from nc.unifi import adapter
    lc, ic = fake.legacy_client(), fake.integration_client()
    snap = run(adapter.fetch({"monitor_controller_logs": True}, lc, ic))
    assert snap.source == "legacy" and len(snap.devices) == 3 and len(snap.clients) == 2
    assert snap.health and snap.events == [] and snap.alarms == []
    run(lc.close()); run(ic.close())


def test_adapter_falls_back_to_integration_when_login_rejected():
    from nc.unifi import adapter
    lc, ic = fake.legacy_client(login_status=401), fake.integration_client()
    snap = run(adapter.fetch({"monitor_controller_logs": True}, lc, ic))
    assert snap.source == "integration"
    assert "legacy" in snap.errors and snap.health is None and snap.events is None
    macs = {d["mac"] for d in snap.devices}
    assert macs == {fake.GW, fake.SW_EG, fake.AP_OG}
    ap = next(d for d in snap.devices if d["mac"] == fake.AP_OG)
    assert ap["uplink"]["uplink_mac"] == fake.SW_EG
    tv = next(c for c in snap.clients if c["name"] == "TV-Box")
    assert tv["ap_mac"] == fake.AP_OG
    run(lc.close()); run(ic.close())


def test_adapter_none_when_both_fail():
    from nc.unifi import adapter
    lc, ic = fake.legacy_client(login_status=401), fake.integration_client(client_key="X")
    snap = run(adapter.fetch({}, lc, ic))
    assert snap.source == "none" and snap.devices == [] and "legacy" in snap.error and "integration" in snap.error
    assert run(adapter.fetch({}, None, None)).error == "UniFi nicht eingerichtet"
    run(lc.close()); run(ic.close())


def test_session_integration_client_follows_settings():
    from nc.unifi import session
    s = {"unifi_enabled": True, "unifi_controller_url": "https://udm.local", "unifi_username": "",
         "unifi_password": "", "unifi_api_key": "", "unifi_site": "default", "unifi_verify_ssl": False}

    async def go():
        a = await session.ensure_integration(s)
        b = await session.ensure_integration({**s, "unifi_api_key": "K"})
        c = await session.ensure_integration({**s, "unifi_api_key": "K"})
        d = await session.ensure_integration({**s, "unifi_api_key": "K2"})
        legacy = await session.ensure_client(s)
        await session.close()
        return a, b, c, d, legacy
    a, b, c, d, legacy = run(go())
    assert a is None and legacy is None and b is c and d is not b
