"""Messung an diesem PC im Server-Prozess (P12)."""
import asyncio
import time

import pytest

from ncommon.measure import probe

OWN_ID = "nc1-" + "c" * 24
OTHER_ID = "nc1-" + "d" * 24


def _fake_measure(results=None):
    results = results or {}

    def fn(label, ip, cfg, prev_over):
        sent, received = results.get(ip, (4, 4))
        return probe.measure_target(label, ip, cfg, prev_over, ping_fn=lambda host, count: {
            "sent": sent, "received": received, "avg_latency_ms": 3.0 if received else None,
            "jitter_ms": 0.5 if received else None})
    return fn


def make_core(results=None, wlan=None):
    from nc.collectors import local_measure as lm
    from nc.settings import store
    cfg = lm.build_cfg(store.get_all(mask_secrets=False))
    return lm.LocalMeasureCore(cfg, probe.build_targets(cfg), log=lm._log, device_id=OWN_ID,
                               measure_fn=_fake_measure(results), wlan_fn=lambda: wlan, mac_fn=None,
                               trace_fn=lambda t: [{"hop": 1, "ip": "192.168.1.1", "host": None,
                                                    "rtt_ms": [1.0, None, 1.2]}])


def install(core):
    from nc.collectors import local_measure as lm
    lm._core, lm._started_ts = core, time.time()
    core.covered_since = time.time() - 60
    core.last_stored_ts, core.last_store_ok = time.time(), True
    core._set_status(running=True)
    return core


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    raise AssertionError("Bedingung nicht erfüllt")


def test_build_cfg_from_settings(nc_db, monkeypatch):
    from nc.collectors import local_measure as lm
    from nc.settings import store
    monkeypatch.setattr(lm.socket, "gethostname", lambda: "BUERO-PC")
    cfg = lm.build_cfg(store.get_all(mask_secrets=False))
    assert cfg["agent"]["device_name"] == "BUERO-PC"
    assert cfg["targets"] == {"gateway": "192.168.1.1", "floor_switch": "", "internet": ["1.1.1.1"]}
    assert cfg["anomaly"] == {"loss_percent_trigger": 1.0, "jitter_ms_trigger": 10.0, "traceroute_on_anomaly": True}
    store.update({"local_device_name": "Server-PC", "local_floor": "1.OG", "local_floor_switch": "192.168.1.3",
                  "local_internet_extra": "9.9.9.9", "local_ping_count": 5})
    cfg = lm.build_cfg(store.get_all(mask_secrets=False))
    assert cfg["agent"]["device_name"] == "Server-PC" and cfg["agent"]["floor"] == "1.OG"
    assert cfg["agent"]["ping_count"] == 5
    assert cfg["targets"]["floor_switch"] == "192.168.1.3" and cfg["targets"]["internet"] == ["1.1.1.1", "9.9.9.9"]
    assert [label for label, _ in probe.build_targets(cfg)] == ["Gateway", "Etagen-Switch", "Internet-1",
                                                                "Internet-2"]


def test_host_settings_are_checked(nc_db):
    from nc.settings import store
    with pytest.raises(Exception):
        store.update({"local_floor_switch": "-n 5 x"})


def test_cycle_stores_like_an_agent(nc_db):
    from nc.db import repo_clients, repo_measurements
    from nc.settings import store
    store.update({"local_device_name": "Server-PC", "local_floor": "EG"})
    wlan = {"connection_type": "WLAN", "wlan_signal_percent": 80, "rssi_dbm": -60, "wlan_channel": 36,
            "band": "5", "bssid": "aa:bb:cc:dd:ee:01", "tx_rate_mbps": 866.0, "mac": "AA:BB:CC:00:00:01"}
    core = make_core(wlan=wlan)
    payload = core.cycle()
    assert payload["device_id"] == OWN_ID and payload["connection_type"] == "WLAN"
    assert "Server-PC" in repo_measurements.devices()
    rows = [r for r in repo_measurements.latest_per_device_target() if r["device_name"] == "Server-PC"]
    assert {r["target_label"] for r in rows} == {"Gateway", "Internet-1"}
    client = repo_clients.get("aa:bb:cc:00:00:01")
    assert client and client["name"] == "Server-PC"
    sample = repo_clients.samples("aa:bb:cc:00:00:01", 0)
    assert sample and sample[0]["rssi"] == -60 and sample[0]["bssid"] == "aa:bb:cc:dd:ee:01"
    core.close()


def test_anomaly_traceroute_and_events_are_stored(nc_db):
    from nc.db import repo_events, repo_traceroutes
    from nc.settings import store
    store.update({"local_device_name": "Server-PC"})
    core = make_core(results={"1.1.1.1": (4, 1)})
    payload = core.cycle()
    assert payload["events"] and payload["events"][0]["category"] == "packet_loss"
    wait_for(lambda: repo_traceroutes.between(0, device_name="Server-PC"))
    tr = repo_traceroutes.between(0, device_name="Server-PC")[0]
    assert tr["target"] == "1.1.1.1" and tr["trigger"] == "anomaly"
    recent = repo_events.recent(50)
    assert any(e["device_name"] == "Server-PC" and e["category"] == "packet_loss" for e in recent)
    core.close()


def test_server_commands_reach_the_local_core(nc_db):
    from nc.db import repo_agent_commands, repo_traceroutes
    from nc.settings import store
    store.update({"local_device_name": "Server-PC"})
    core = make_core()
    cid = repo_agent_commands.create("Server-PC", "traceroute", {"target": "9.9.9.9", "trigger": "mark"})
    core.cycle()
    wait_for(lambda: repo_traceroutes.between(0, device_name="Server-PC"))
    wait_for(lambda: (repo_agent_commands.get(cid) or {}).get("done_ts"))
    assert repo_agent_commands.get(cid)["result"]["traceroute_id"]
    mid = repo_agent_commands.create("Server-PC", "measure_now", {})
    core.poll_commands()
    assert core.wake.is_set()
    core.cycle()
    assert repo_agent_commands.get(mid)["result"]["ok"] is True
    core.close()


def _report(device_id, name="Server-PC-Agent"):
    return {"device_name": name, "floor": "EG", "ts": time.time(), "device_id": device_id,
            "measurements": [{"target_label": "Gateway", "target_ip": "192.168.1.1", "sent": 4, "received": 4,
                              "avg_latency_ms": 1.0, "jitter_ms": 0.1}]}


def test_separate_agent_on_server_pc_is_not_counted_twice(clients):
    from nc.db import repo_measurements
    remote, _local = clients
    install(make_core())
    r = remote.post("/api/report", json=_report(OWN_ID))
    assert r.status_code == 200 and r.json() == {"status": "duplicate", "commands": []}
    assert "Server-PC-Agent" not in repo_measurements.devices()
    r = remote.post("/api/v2/traceroute", json={"device_name": "Server-PC-Agent", "target": "1.1.1.1",
                                                "device_id": OWN_ID, "hops": []})
    assert r.status_code == 200 and r.json() == {"id": 0}
    # anderer PC: normal gespeichert
    r = remote.post("/api/report", json=_report(OTHER_ID, "PC-Kueche"))
    assert r.json()["status"] == "ok" and "PC-Kueche" in repo_measurements.devices()
    # alter Agent ohne device_id: normal gespeichert
    body = _report(None, "PC-Alt")
    body.pop("device_id")
    assert remote.post("/api/report", json=body).json()["status"] == "ok"


def test_buffered_agent_reports_from_before_local_coverage_are_kept(clients):
    from nc.db import repo_measurements
    remote, _local = clients
    install(make_core())
    old = _report(OWN_ID, "Agent-Ausfall")
    old["ts"] = time.time() - 3600  # aus dem Zwischenspeicher nachgeliefert
    assert remote.post("/api/report", json=old).json()["status"] == "ok"
    assert "Agent-Ausfall" in repo_measurements.devices()


def test_commands_for_duplicate_agent_name_go_to_local_core(clients):
    from nc.db import repo_agent_commands, repo_traceroutes
    from nc.settings import store
    remote, _local = clients
    store.update({"local_device_name": "Server-PC"})
    core = install(make_core())
    assert remote.post("/api/report", json=_report(OWN_ID, "Agent-Name")).json()["status"] == "duplicate"
    cid = repo_agent_commands.create("Agent-Name", "traceroute", {"target": "9.9.9.9", "trigger": "mark"})
    mid = repo_agent_commands.create("Agent-Name", "measure_now", {})
    core.cycle()
    wait_for(lambda: (repo_agent_commands.get(cid) or {}).get("done_ts"))
    tr_id = repo_agent_commands.get(cid)["result"]["traceroute_id"]
    assert repo_traceroutes.get(tr_id)["device_name"] == "Server-PC"
    core.cycle()
    assert repo_agent_commands.get(mid)["result"]["ok"] is True
    core.close()


def test_agent_counts_again_when_local_measure_is_off_or_stale(clients):
    from nc.collectors import local_measure as lm
    from nc.db import repo_measurements
    from nc.settings import store
    remote, _local = clients
    core = install(make_core())
    store.update({"local_measure_enabled": False})
    assert not lm.owns_device(OWN_ID)
    assert remote.post("/api/report", json=_report(OWN_ID)).json()["status"] == "ok"
    assert "Server-PC-Agent" in repo_measurements.devices()
    store.update({"local_measure_enabled": True})
    assert lm.owns_device(OWN_ID)
    core.last_stored_ts = time.time() - 3600  # hängt seit einer Stunde
    assert not lm.owns_device(OWN_ID)


def test_failed_local_store_lets_agent_reports_count(clients, monkeypatch):
    """Codex-Fund: schlägt das Speichern der eigenen Messung fehl, zählt der Agent wieder."""
    from nc.collectors import local_measure as lm
    remote, _local = clients
    core = install(make_core())
    assert lm.owns_device(OWN_ID, time.time())

    original = lm.store_report

    def broken(*a, **kw):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(lm, "store_report", broken)
    assert core.cycle() and not core.last_store_ok
    assert not lm.owns_device(OWN_ID, time.time())
    assert remote.post("/api/report", json=_report(OWN_ID)).json()["status"] == "ok"
    monkeypatch.setattr(lm, "store_report", original)
    core.cycle()
    assert lm.owns_device(OWN_ID, time.time())
    core.close()


def test_status_endpoint(clients):
    remote, _local = clients
    r = remote.get("/api/v2/local/status")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True and body["running"] is False and body["device_id"].startswith("nc1-")
    core = install(make_core())
    core.cycle()
    body = remote.get("/api/v2/local/status").json()
    assert body["running"] is True and body["device_id"] == OWN_ID
    assert [t["label"] for t in body["targets"]] == ["Gateway", "Internet-1"]
    assert [m["level"] for m in body["measurements"]] == ["ok", "ok"]
    assert body["last_cycle_ts"]


def test_loop_measures_restarts_on_settings_change_and_stops(nc_db, monkeypatch):
    from nc.collectors import local_measure as lm
    from nc.db import repo_measurements
    from nc.settings import store
    made = []

    def fake_make(cfg):
        core = lm.LocalMeasureCore(cfg, probe.build_targets(cfg), log=lm._log, device_id=OWN_ID,
                                   measure_fn=_fake_measure(), wlan_fn=lambda: None, mac_fn=None)
        made.append(core)
        return core
    monkeypatch.setattr(lm, "_make_core", fake_make)
    monkeypatch.setattr(lm, "DISABLED_RECHECK_S", 0.05)
    store.update({"local_device_name": "Loop-PC"})

    async def scenario():
        task = asyncio.create_task(lm.local_measure_loop())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if "Loop-PC" in repo_measurements.devices():
                break
        assert "Loop-PC" in repo_measurements.devices()
        store.update({"local_device_name": "Loop-PC-2"})
        lm.current().wake.set()  # sonst erst nach dem Intervall
        for _ in range(100):
            await asyncio.sleep(0.02)
            if "Loop-PC-2" in repo_measurements.devices():
                break
        assert "Loop-PC-2" in repo_measurements.devices() and len(made) == 2
        store.update({"local_measure_enabled": False})
        lm.current().wake.set()
        for _ in range(100):
            await asyncio.sleep(0.02)
            if lm.current() is None:
                break
        assert lm.current() is None
        store.update({"local_measure_enabled": True})
        for _ in range(100):
            await asyncio.sleep(0.02)
            if lm.current() is not None:
                break
        assert lm.current() is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert lm.current() is None  # Abbruch räumt den Messkern ab, nichts misst weiter

    asyncio.run(scenario())
    assert any("ausgeschaltet" in line for line in lm._log_lines)


def test_loop_is_registered():
    import nc.collectors.local_measure  # noqa: F401
    from nc.core.registry import REGISTRY
    assert "local_measure" in REGISTRY.loops


def test_cancel_during_core_creation_leaves_no_running_core(nc_db, monkeypatch):
    """Codex-Fund: Abbruch, während der Messkern noch entsteht, darf keinen Kern übrig lassen."""
    import threading
    from nc.collectors import local_measure as lm
    gate, entered, made = threading.Event(), threading.Event(), []

    def slow_make(cfg):
        entered.set()
        gate.wait(5)
        core = lm.LocalMeasureCore(cfg, probe.build_targets(cfg), log=lm._log, device_id=OWN_ID,
                                   measure_fn=_fake_measure(), wlan_fn=lambda: None, mac_fn=None)
        made.append(core)
        return core
    monkeypatch.setattr(lm, "_make_core", slow_make)

    async def scenario():
        task = asyncio.create_task(lm.local_measure_loop())
        await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0.05)
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert lm.current() is None
    assert made and made[0].stop_event.is_set()
    assert made[0].submit_report({"ts": time.time()}) is None  # gestoppt: speichert nichts mehr
