"""MeasureCore mit einem Übertragungsweg im Speicher (ohne HTTP, ohne Ping)."""
import threading
import time

import pytest

from ncommon.measure import core as core_mod
from ncommon.measure import probe
from ncommon.measure.core import MeasureCore


def make_cfg(**anomaly):
    a = {"loss_percent_trigger": 1.0, "jitter_ms_trigger": 10.0, "traceroute_on_anomaly": True}
    a.update(anomaly)
    return {"agent": {"device_name": "PC-Test", "floor": "EG", "report_interval_seconds": 10, "ping_count": 4},
            "targets": {"gateway": "192.168.1.1", "floor_switch": "", "internet": ["1.1.1.1"]},
            "anomaly": a}


def fake_measure(results):
    """results: Ziel -> (sent, received, jitter)"""
    def fn(label, ip, cfg, prev_over):
        sent, received, jitter = results.get(ip, (4, 4, 1.0))
        return probe.measure_target(label, ip, cfg, prev_over, ping_fn=lambda host, count: {
            "sent": sent, "received": received, "avg_latency_ms": 2.0 if received else None,
            "jitter_ms": jitter if received else None})
    return fn


class MemCore(MeasureCore):
    def __init__(self, cfg, results=None, deliver=True, **kw):
        self.reports, self.traces, self.results_posted = [], [], []
        self.pending_cmds: list = []
        self.deliver_ok = deliver
        kw.setdefault("wlan_fn", lambda: None)
        kw.setdefault("trace_fn", lambda target: [{"hop": 1, "ip": "192.168.1.1", "host": None,
                                                   "rtt_ms": [1.0, 1.0, 1.0]}])
        kw.setdefault("mac_fn", None)
        super().__init__(cfg, probe.build_targets(cfg), log=lambda s: None,
                         measure_fn=fake_measure(results or {}), **kw)

    def submit_report(self, payload):
        if not self.deliver_ok:
            return None
        self.reports.append(payload)
        cmds, self.pending_cmds = self.pending_cmds, []
        return cmds

    def submit_traceroute(self, payload):
        self.traces.append(payload)
        return True, len(self.traces)

    def post_result(self, command_id, result):
        self.results_posted.append((command_id, result))
        return True

    def fetch_commands(self):
        cmds, self.pending_cmds = self.pending_cmds, []
        return cmds


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    raise AssertionError("Bedingung nicht erfüllt")


def test_cycle_builds_report_with_device_id_and_status():
    c = MemCore(make_cfg(), device_id="nc1-" + "a" * 24)
    payload = c.cycle()
    assert c.reports == [payload]
    assert payload["device_id"] == "nc1-" + "a" * 24
    assert [m["target_label"] for m in payload["measurements"]] == ["Gateway", "Internet-1"]
    assert payload["events"] == [] and payload["connection_type"] == "LAN"
    snap = c.snapshot()
    assert snap["device_id"] == "nc1-" + "a" * 24
    assert [r["level"] for r in snap["measurements"]] == ["ok", "ok"]
    c.close()


def test_no_device_id_key_without_id():
    c = MemCore(make_cfg())
    assert "device_id" not in c.cycle()
    c.close()


def test_anomaly_on_internet_starts_one_traceroute_with_cooldown():
    c = MemCore(make_cfg(), results={"1.1.1.1": (4, 2, 1.0)}, device_id="nc1-" + "b" * 24)
    c.cycle()
    wait_for(lambda: c.traces)
    assert c.traces[0]["trigger"] == "anomaly" and c.traces[0]["target"] == "1.1.1.1"
    assert c.traces[0]["device_id"] == "nc1-" + "b" * 24
    c.cycle()
    time.sleep(0.1)
    assert len(c.traces) == 1  # Sperrzeit je Ziel
    assert c.snapshot()["last_traceroute"]["sent"] is True
    c.close()


def test_gateway_anomaly_does_not_trace():
    c = MemCore(make_cfg(), results={"192.168.1.1": (4, 0, 0)})
    payload = c.cycle()
    assert payload["events"][0]["severity"] == "critical"
    time.sleep(0.1)
    assert c.traces == []
    c.close()


def test_commands_from_report_are_handled():
    c = MemCore(make_cfg())
    c.pending_cmds = [{"id": 7, "kind": "traceroute", "payload": {"target": "9.9.9.9", "trigger": "mark"}},
                      {"id": 8, "kind": "measure_now", "payload": {}},
                      {"id": 9, "kind": "unbekannt", "payload": {}},
                      {"id": 10, "kind": "traceroute", "payload": {"target": "-rf"}}]
    c.cycle()
    wait_for(lambda: c.traces)
    assert c.traces[0]["command_id"] == 7 and c.traces[0]["trigger"] == "command"
    posted = dict(c.results_posted)
    assert posted[9]["ok"] is False and posted[10]["error"] == "Ungültiges Ziel"
    assert 8 not in posted and c.wake.is_set()
    c.cycle()  # beantwortet den measure_now-Auftrag
    assert dict(c.results_posted)[8]["ok"] is True
    c.close()


def test_undelivered_report_answers_measure_now_with_not_ok():
    c = MemCore(make_cfg(), deliver=False)
    c.handle_command({"id": 1, "kind": "measure_now", "payload": {}})
    c.cycle()
    assert c.results_posted == [(1, {"ok": False, "report_ts": pytest.approx(time.time(), abs=5),
                                     "events": 0, "measurements": 2})]
    c.close()


def test_run_polls_commands_between_long_intervals(monkeypatch):
    monkeypatch.setattr(core_mod, "COMMAND_POLL_SECONDS", 0.05)
    cfg = make_cfg()
    cfg["agent"]["report_interval_seconds"] = 60
    c = MemCore(cfg)
    t = threading.Thread(target=c.run, daemon=True)
    t.start()
    wait_for(lambda: c.reports)
    c.pending_cmds = [{"id": 3, "kind": "measure_now", "payload": {}}]
    wait_for(lambda: len(c.reports) >= 2)  # Auftrag per Zusatzabfrage geholt, sofort gemessen
    c.stop()
    t.join(2)
    assert not t.is_alive() and c.snapshot()["running"] is False
    assert c.close()


def test_start_trace_after_close_is_ignored():
    c = MemCore(make_cfg())
    c.close()
    assert c.start_trace("1.1.1.1", "manual") is None
    assert c.snapshot()["traces_running"] == 0
