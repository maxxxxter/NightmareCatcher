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
