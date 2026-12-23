"""P10-D2: Router-Neustart über sinkende Uptime erkennen (auch über Server-Neustart)."""


def _s():
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    s["event_cooldown_seconds"] = 0
    return s


def _gw(uptime):
    return {"mac": "gw", "name": "UDM", "type": "udm", "state": 1, "uptime": uptime,
            "system-stats": {"cpu": "5", "mem": "20"}}


def _reboots():
    from nc.db import repo_events
    return [e["severity"] for e in repo_events.since(0) if e["category"] == "gateway_reboot"]


def test_reboot_detected_when_uptime_drops_late(nc_db):
    from nc.collectors import unifi_devices
    s = _s()
    unifi_devices.process_devices([_gw(86_400)], s, 100.0)
    unifi_devices.process_devices([_gw(86_430)], s, 130.0)
    assert _reboots() == []
    # UDM liefert erst 4 min nach dem Boot wieder Daten: Uptime 240 s > 3 x Abfrageintervall
    unifi_devices.process_devices([_gw(240)], s, 500.0)
    assert _reboots() == ["critical"]
    unifi_devices.process_devices([_gw(270)], s, 530.0)
    assert _reboots() == ["critical"]


def test_reboot_detected_across_server_restart(nc_db):
    from nc.collectors import unifi_devices
    s = _s()
    unifi_devices.process_devices([_gw(86_400)], s, 100.0)
    unifi_devices.reset()            # Server-Neustart: Speicher weg, DB bleibt
    unifi_devices.process_devices([_gw(300)], s, 900.0)
    assert _reboots() == ["critical"]


def test_first_value_without_history_is_only_info(nc_db):
    from nc.collectors import unifi_devices
    s = _s()
    unifi_devices.process_devices([_gw(120)], s, 100.0)
    assert _reboots() == ["info"]
    unifi_devices.process_devices([_gw(150)], s, 130.0)
    assert _reboots() == ["info"]


def test_first_value_long_uptime_no_event(nc_db):
    from nc.collectors import unifi_devices
    unifi_devices.process_devices([_gw(5000)], _s(), 100.0)
    assert _reboots() == []
