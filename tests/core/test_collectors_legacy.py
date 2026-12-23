"""v1.4-UniFi-Auswertung, jetzt direkt gegen die P2-Collector-Module."""


def _settings():
    from nc.settings import store
    return store.get_all(mask_secrets=False)


def test_process_devices_ports_offline_floor(nc_db):
    from nc.collectors import unifi_devices
    from nc.db import repo_events, repo_unifi
    s = _settings()
    sw = {"mac": "sw1", "name": "Switch 1.OG", "type": "usw", "state": 1,
          "port_table": [{"port_idx": 3, "up": True, "rx_errors": 0, "tx_errors": 0}]}
    unifi_devices.process_devices([sw], s, 1000.0)
    sw2 = dict(sw, state=0, port_table=[{"port_idx": 3, "up": True, "rx_errors": 20, "tx_errors": 0}])
    unifi_devices.process_devices([sw2], s, 1030.0)
    cats = [e["category"] for e in repo_events.since(0)]
    assert "port_errors" in cats and "device_offline" in cats
    assert repo_unifi.latest_devices()[0]["floor"] == "1.OG"


def test_rename_updates_auto_floor(nc_db):
    from nc.collectors import unifi_devices
    from nc.db import repo_events, repo_unifi
    s = _settings()
    unifi_devices.process_devices([{"mac": "ap1", "name": "AP EG", "type": "uap", "state": 1}], s, 1.0)
    unifi_devices.process_devices([{"mac": "ap1", "name": "AP Keller", "type": "uap", "state": 1}], s, 2.0)
    assert repo_unifi.floor_entries()["ap1"]["floor"] == "Keller"
    assert any(e["category"] == "device_renamed" for e in repo_events.since(0))


def test_gateway_and_health_feed_state_and_wan_context(nc_db):
    from nc.collectors import unifi_devices, unifi_gateway
    from nc.core import state
    from nc.db import repo_events, repo_wan_context
    s = _settings()
    gw = {"mac": "gw", "name": "UDM", "type": "udm", "state": 1, "uptime": 10,
          "system-stats": {"cpu": "95", "mem": "40"}, "general_temperature": 50}
    unifi_devices.process_devices([gw], s, 100.0)
    unifi_gateway.check_health([{"subsystem": "www", "latency": 120, "status": "ok"},
                                {"subsystem": "wan", "status": "error"}], s, 100.0)
    assert state.gateway_health["levels"]["cpu"] == "critical"
    assert state.gateway_health["wan_latency_ms"] == 120
    cats = {e["category"] for e in repo_events.since(0)}
    assert {"gateway_load", "gateway_reboot", "wan_latency", "wan_status"} <= cats
    wc = repo_wan_context.latest("unifi_gateway")
    assert wc["latency_ms"] == 120 and wc["up"] is False


def test_wifi_radio_thresholds(nc_db):
    from nc.collectors import unifi_devices
    from nc.db import repo_events
    s = _settings()
    ap = {"mac": "ap1", "name": "AP 1.OG", "type": "uap", "state": 1,
          "radio_table_stats": [{"name": "ng", "satisfaction": 40, "cu_total": 78},
                                {"name": "na", "satisfaction": -1, "cu_total": 10}]}
    unifi_devices.process_devices([ap], s, 1.0)
    evs = repo_events.since(0)
    assert any(e["category"] == "wifi_quality" and e["severity"] == "critical" for e in evs)
    assert any(e["category"] == "wifi_congestion" and e["severity"] == "warning" for e in evs)
    assert len(evs) == 2


def test_controller_log_scan_dedup_and_wifi_filter(nc_db):
    from nc.collectors import controller_log
    from nc.db import repo_events
    logs = [{"_id": "1", "key": "EVT_SW_Disconnected", "msg": "Switch lost contact", "sw_name": "SW"},
            {"_id": "2", "key": "EVT_AP_RADAR", "msg": "Radar detected", "ap_name": "AP"},
            {"_id": "3", "key": "EVT_LU_Connected", "msg": "user joined"}]
    controller_log.scan_controller_logs(logs, [], 1.0, include_wifi=False)
    controller_log.scan_controller_logs(logs, [], 2.0, include_wifi=False)
    assert [e["device_name"] for e in repo_events.since(0)] == ["SW"]


def test_ping_record_emits_and_buffers(nc_db):
    from nc.collectors import ping
    from nc.core import state
    from nc.db import repo_events, repo_ping
    s = _settings()
    targets = ping.check_targets(s)
    ping.record(targets, [None, 300.0], s, 1000.0)
    assert state.ping_samples["Gateway"].last()["rtt"] is None
    cats = {e["category"] for e in repo_events.since(0)}
    assert cats == {"internet_ping_latency"}            # ein einzelner Timeout zählt noch nicht
    ping.record(targets, [None, 20.0], s, 1002.0)
    ping.record(targets, [None, 20.0], s, 1004.0)
    cats = {e["category"] for e in repo_events.since(0)}
    assert cats == {"ping_timeout", "internet_ping_latency"}
    assert repo_ping.raw("Internet", 0)[0]["rtt_ms"] == 300.0


def test_ping_record_internet_and_watch_categories(nc_db):
    """Gateway: ping_*, Internet: internet_ping_* (Bereich internet), Wächter: watch_*."""
    from ncommon.categories import CATEGORIES
    from nc.collectors import ping
    from nc.db import repo_events
    s = dict(_settings(), watch_targets=[{"name": "NAS", "host": "192.168.1.5"}])
    targets = ping.check_targets(s)
    for i in range(3):                                  # Timeouts zählen erst in Folge
        ping.record(targets, [300.0, None, None], s, 1000.0 + i)
    by_cat = {e["category"]: e for e in repo_events.since(0)}
    assert set(by_cat) == {"ping_latency", "internet_ping_timeout", "watch_timeout"}
    assert "zu Gateway" in by_cat["ping_latency"]["message"]
    assert "zu Internet" in by_cat["internet_ping_timeout"]["message"]
    assert by_cat["watch_timeout"]["device_name"] == "NAS"
    assert CATEGORIES["internet_ping_timeout"]["area"] == "internet"
    assert CATEGORIES["internet_ping_latency"]["toggle"] == "monitor_ping"
    assert CATEGORIES["ping_timeout"]["area"] == "lan"
