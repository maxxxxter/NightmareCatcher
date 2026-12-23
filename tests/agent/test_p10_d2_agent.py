"""P10-D2: Fehlerkorrekturen im Agenten (Schweregrad, Verbindungsart, Stoppen)."""
import agent as agent_mod
from agent import AgentCore, build_targets

from conftest import make_cfg
from test_agent_core import FakeServer, fake_ping


def _core(cfg, wlan=None):
    return AgentCore(cfg, build_targets(cfg), FakeServer().client(), outbox=None,
                     log=lambda m: None, trace_fn=lambda t: [], wlan_fn=lambda: wlan,
                     mac_fn=lambda: None)


def test_single_lost_ping_is_only_warning(monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 1}))
    cfg = make_cfg(ping_count=8)
    _, ev = agent_mod._measure("Internet-1", "1.1.1.1", cfg)
    assert ev["severity"] == "warning"


def test_two_lost_pings_are_critical(monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 2}))
    _, ev = agent_mod._measure("Internet-1", "1.1.1.1", make_cfg(ping_count=8))
    assert ev["severity"] == "critical"


def test_single_loss_twice_in_a_row_is_critical(monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 1}))
    cfg = make_cfg(ping_count=8)
    core = _core(cfg)
    try:
        def sev(payload):
            return [e["severity"] for e in payload["events"] if e["detail"]["target_ip"] == "1.1.1.1"]
        assert sev(core.cycle()) == ["warning"]
        lv = {r["label"]: r["level"] for r in core.snapshot()["measurements"]}
        assert lv["Internet-1"] == "warning"
        assert sev(core.cycle()) == ["critical"]
        assert {r["label"]: r["level"] for r in core.snapshot()["measurements"]}["Internet-1"] == "critical"
        # wieder sauber -> Zähler zurückgesetzt
        monkeypatch.setattr(agent_mod, "ping_host", fake_ping())
        core.cycle()
        monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 1}))
        assert sev(core.cycle()) == ["warning"]
    finally:
        core.close()


def test_total_loss_stays_critical(monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 8}))
    _, ev = agent_mod._measure("Internet-1", "1.1.1.1", make_cfg(ping_count=8))
    assert ev["severity"] == "critical"


def test_wlan_without_location_permission_reports_wlan(monkeypatch):
    import wlan_utils
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping())
    cfg = make_cfg()
    core = AgentCore(cfg, build_targets(cfg), FakeServer().client(), log=lambda m: None,
                     trace_fn=lambda t: [], wlan_fn=lambda: None, mac_fn=lambda: None,
                     wlan_problem_fn=lambda: wlan_utils.PROBLEM_LOCATION)
    try:
        p = core.cycle()
        assert p["connection_type"] == "WLAN"
        assert p["rssi_dbm"] is None and p["bssid"] is None and p["wlan_signal_percent"] is None
        assert core.snapshot()["wlan_problem"] == wlan_utils.PROBLEM_LOCATION
    finally:
        core.close()


def test_no_wlan_adapter_reports_lan(monkeypatch):
    import wlan_utils
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping())
    cfg = make_cfg()
    for problem in (None, wlan_utils.PROBLEM_NO_ADAPTER):
        core = AgentCore(cfg, build_targets(cfg), FakeServer().client(), log=lambda m: None,
                         trace_fn=lambda t: [], wlan_fn=lambda: None, mac_fn=lambda: None,
                         wlan_problem_fn=lambda: problem)
        try:
            assert core.cycle()["connection_type"] == "LAN"
        finally:
            core.close()


def test_default_wlan_fn_uses_last_problem():
    cfg = make_cfg()
    import wlan_utils
    core = AgentCore(cfg, build_targets(cfg), FakeServer().client(), mac_fn=lambda: None)
    try:
        assert core.wlan_problem_fn is wlan_utils.last_problem
    finally:
        core.close()


def _slow_trace(seconds):
    import time as _t

    def trace(target):
        _t.sleep(seconds)
        return [{"hop": 1, "ip": target, "host": None, "rtt_ms": [1.0]}]
    return trace


def test_close_waits_for_running_traceroute(tmp_path):
    from outbox import Outbox
    server = FakeServer()
    cfg = make_cfg()
    logs = []
    ob = Outbox(tmp_path / "ob.db")
    core = AgentCore(cfg, build_targets(cfg), server.client(), outbox=ob, log=logs.append,
                     trace_fn=_slow_trace(0.3), wlan_fn=lambda: None, mac_fn=lambda: None)
    core.start_trace("1.1.1.1", "manual")
    assert core.close(timeout=5) is True
    ob.close()
    assert "/api/v2/traceroute" in server.paths("POST")
    assert not any("fehlgeschlagen" in m for m in logs)


def test_close_timeout_logs_and_late_error_is_logged(tmp_path):
    import time as _t

    from outbox import Outbox
    server = FakeServer()
    server.online = False          # Traceroute landet im Zwischenspeicher ...
    cfg = make_cfg()
    logs = []
    ob = Outbox(tmp_path / "ob.db")
    core = AgentCore(cfg, build_targets(cfg), server.client(), outbox=ob, log=logs.append,
                     trace_fn=_slow_trace(0.5), wlan_fn=lambda: None, mac_fn=lambda: None)
    fut = core.start_trace("1.1.1.1", "manual")
    assert core.close(timeout=0.05) is False
    assert any("noch nicht fertig" in m for m in logs)
    ob.close()                     # ... der ist aber schon geschlossen
    assert fut.result(timeout=3) is None
    _t.sleep(0.05)
    assert any("Traceroute zu 1.1.1.1 fehlgeschlagen" in m for m in logs)
    assert core.snapshot()["traces_running"] == 0


def test_close_without_traces_returns_immediately():
    cfg = make_cfg()
    core = _core(cfg)
    assert core.close() is True
