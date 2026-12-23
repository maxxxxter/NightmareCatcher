"""P10-D2: Port-Zähler bei Wechsel alte API <-> Integration API, fehlender Port-Zustand."""
from nc.unifi import normalize

S = {"event_cooldown_seconds": 0, "unifi_port_error_delta_warn": 10}
MAC = "aa:bb:cc:00:00:01"


def _legacy(err, up=True):
    return {"mac": MAC, "port_table": [{"port_idx": 1, "up": up, "speed": 1000, "is_uplink": True,
                                        "rx_errors": err, "tx_errors": 0, "rx_dropped": 0, "tx_dropped": 0}]}


def _integration(state="UP"):
    port = {"idx": 1, "speedMbps": 1000}
    if state is not None:
        port["state"] = state
    dev = normalize.device_from_integration(
        {"id": "x", "macAddress": MAC, "name": "SW", "state": "ONLINE", "features": ["switching"]},
        {"interfaces": {"ports": [port]}})
    dev["port_table"][0]["is_uplink"] = True
    return dev


def _events(nc_db):
    from nc.db import repo_events
    return [e["category"] for e in repo_events.since(0)]


def test_source_switch_does_not_produce_fake_error_jump(nc_db):
    from nc.collectors import unifi_ports
    unifi_ports.check_ports(_legacy(5000), "SW", MAC, None, S, 1.0)
    unifi_ports.check_ports(_integration(), "SW", MAC, None, S, 2.0)
    unifi_ports.check_ports(_legacy(5003), "SW", MAC, None, S, 3.0)
    assert _events(nc_db) == []
    # danach zählt die alte API wieder normal
    unifi_ports.check_ports(_legacy(5100), "SW", MAC, None, S, 4.0)
    assert _events(nc_db) == ["port_errors"]


def test_missing_counters_are_unknown_not_zero(nc_db):
    from nc.collectors import unifi_ports
    dev = _legacy(5000)
    unifi_ports.check_ports(dev, "SW", MAC, None, S, 1.0)
    for k in ("rx_errors", "tx_errors", "rx_dropped", "tx_dropped"):
        dev["port_table"][0].pop(k)
    unifi_ports.check_ports(dev, "SW", MAC, None, S, 2.0)
    assert unifi_ports._last_port_stats[(MAC, 1)]["rx_errors"] is None
    unifi_ports.check_ports(_legacy(5000), "SW", MAC, None, S, 3.0)
    assert _events(nc_db) == []


def test_integration_without_state_is_no_port_down(nc_db):
    from nc.collectors import unifi_ports
    dev = _integration(state=None)
    assert dev["port_table"][0]["up"] is None
    unifi_ports.check_ports(_integration("UP"), "SW", MAC, None, S, 1.0)
    unifi_ports.check_ports(dev, "SW", MAC, None, S, 2.0)
    assert _events(nc_db) == []
    # echtes DOWN wird weiterhin gemeldet
    unifi_ports.check_ports(_integration("DOWN"), "SW", MAC, None, S, 3.0)
    assert _events(nc_db) == ["port_down"]
