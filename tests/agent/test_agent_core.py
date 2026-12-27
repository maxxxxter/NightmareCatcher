"""Messkern: Report-Inhalt, Zwischenspeicher, Befehlskanal (F3), Traceroute (F2)."""
import json
import threading
import time

import httpx
import pytest

import agent as agent_mod
from agent import AgentCore, build_targets
from conftest import make_cfg
from outbox import Outbox
from ncommon.measure import core as measure_core

WLAN = {"connection_type": "WLAN", "ssid": "Heimnetz", "bssid": "aa:bb:cc:dd:ee:01",
        "wlan_signal_percent": 80, "rssi_dbm": -60, "rssi_estimated": False, "wlan_channel": 36,
        "band": "5", "tx_rate_mbps": 866.7, "rx_rate_mbps": 780.0, "radio_type": "802.11ac",
        "mac": "11:22:33:44:55:66"}
HOPS = [{"hop": 1, "ip": "192.168.1.1", "host": None, "rtt_ms": [1.0, 1.0, 1.0]},
        {"hop": 2, "ip": "1.1.1.1", "host": None, "rtt_ms": [12.0, None, 11.0]}]


class FakeServer:
    """Kleiner Server-Ersatz über httpx.MockTransport."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict, dict]] = []
        self.online = True
        self.status = {}          # Pfad -> HTTP-Status
        self.next_commands = []   # Aufträge für die nächste Report-Antwort
        self.mark_commands = []
        self.lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not self.online:
            raise httpx.ConnectError("offline", request=request)
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        with self.lock:
            self.requests.append((request.method, path, body, dict(request.headers)))
        code = self.status.get(path, 200)
        if code != 200:
            return httpx.Response(code, json={"detail": "x"})
        if path == "/api/report":
            cmds, self.next_commands = self.next_commands, []
            return httpx.Response(200, json={"status": "ok", "commands": cmds})
        if path == "/api/v2/traceroute":
            return httpx.Response(200, json={"id": 42})
        if path == "/api/v2/agent/commands":
            cmds, self.next_commands = self.next_commands, []
            return httpx.Response(200, json={"commands": cmds})
        if path == "/api/v2/mark":
            return httpx.Response(200, json={"status": "ok", "ts": 1.0, "commands": self.mark_commands})
        return httpx.Response(200, json={"status": "ok"})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def paths(self, method=None):
        return [p for m, p, _, _ in self.requests if method is None or m == method]

    def bodies(self, path):
        return [b for _, p, b, _ in self.requests if p == path]


def fake_ping(loss_for=None):
    loss_for = loss_for or {}

    def ping(ip, count=8):
        received = count - loss_for.get(ip, 0)
        return {"sent": count, "received": received, "avg_latency_ms": 5.0 if received else None,
                "jitter_ms": 1.0 if received else None, "rtts": []}
    return ping


@pytest.fixture()
def server():
    return FakeServer()


@pytest.fixture()
def make_core(server, monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping())
    created = []

    def make(cfg=None, outbox=None, wlan=WLAN, trace_fn=None, logs=None, statuses=None, **kw):
        cfg = cfg or make_cfg()
        core = AgentCore(cfg, build_targets(cfg), server.client(), outbox=outbox,
                         log=(logs.append if logs is not None else (lambda m: None)),
                         on_status=(statuses.append if statuses is not None else None),
                         trace_fn=trace_fn or (lambda target: HOPS), wlan_fn=lambda: wlan,
                         mac_fn=lambda: "de:ad:be:ef:00:01", **kw)
        created.append(core)
        return core
    yield make
    for c in created:
        c.close()


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


# --------------------------------------------------------------------------- Report (F1)

def test_report_carries_wlan_telemetry_and_version(make_core, server):
    core = make_core()
    payload = core.cycle()
    sent = server.bodies("/api/report")[0]
    assert sent == payload
    assert sent["connection_type"] == "WLAN"
    assert sent["rssi_dbm"] == -60 and sent["band"] == "5" and sent["bssid"] == "aa:bb:cc:dd:ee:01"
    assert sent["tx_rate_mbps"] == 866.7 and sent["wlan_signal_percent"] == 80 and sent["wlan_channel"] == 36
    assert sent["mac"] == "11:22:33:44:55:66"  # WLAN-Adapter vor Haupt-MAC
    assert sent["agent_version"].startswith("v2.")
    assert [m["target_label"] for m in sent["measurements"]] == ["Gateway", "Internet-1", "Internet-2"]
    assert "x-agent-token" not in server.requests[0][3]


def test_report_lan_uses_main_mac_and_no_wlan_fields(make_core, server):
    make_core(wlan=None).cycle()
    sent = server.bodies("/api/report")[0]
    assert sent["connection_type"] == "LAN"
    assert sent["mac"] == "de:ad:be:ef:00:01"
    assert sent["rssi_dbm"] is None and sent["bssid"] is None and sent["band"] is None


def test_report_validates_against_contract_model(make_core, server):
    from nc.api.models import ReportIn, TracerouteIn
    make_core().cycle()
    ReportIn(**server.bodies("/api/report")[0])
    TracerouteIn(device_name="PC", target="1.1.1.1", trigger="command", command_id=1, hops=HOPS)


def test_token_header_is_sent(make_core, server):
    make_core(cfg=make_cfg(agent_token="geheim")).cycle()
    assert server.requests[0][3]["x-agent-token"] == "geheim"


def test_status_snapshot_after_cycle(make_core, server, monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"8.8.8.8": 4}))
    statuses = []
    make_core(statuses=statuses).cycle()
    s = statuses[-1]
    assert s["server"] == "ok" and s["connection_type"] == "WLAN" and s["wlan"]["ssid"] == "Heimnetz"
    levels = {m["label"]: m["level"] for m in s["measurements"]}
    assert levels == {"Gateway": "ok", "Internet-1": "ok", "Internet-2": "critical"}
    assert s["events_last_cycle"] == 1 and s["last_report_ts"]


def test_measures_targets_in_parallel(make_core, monkeypatch):
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def slow_ping(ip, count=8):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.2)
        with lock:
            active["now"] -= 1
        return {"sent": 4, "received": 4, "avg_latency_ms": 5.0, "jitter_ms": 1.0, "rtts": []}

    monkeypatch.setattr(agent_mod, "ping_host", slow_ping)
    make_core().cycle()
    assert active["max"] == 3


# --------------------------------------------------------------------------- Zwischenspeicher

def test_buffers_while_offline_and_reports_disconnect(make_core, server, tmp_path):
    box = Outbox(tmp_path / "o.db")
    core = make_core(outbox=box)
    server.online = False
    core.deliver({"device_name": "PC-Test", "floor": "EG", "ts": 100.0, "measurements": [], "events": []})
    core.deliver({"device_name": "PC-Test", "floor": "EG", "ts": 110.0, "measurements": [], "events": []})
    core.deliver({"device_name": "PC-Test", "target": "1.1.1.1", "ts": 120.0, "hops": HOPS},
                 agent_mod.TRACEROUTE_PATH)
    assert server.requests == [] and box.count() == 3 and box.offline_since == 100.0
    assert core.status["server"] == "offline" and core.status["outbox"] == 3

    server.online = True
    core.deliver({"device_name": "PC-Test", "floor": "EG", "ts": 190.0, "measurements": [], "events": []})
    assert box.count() == 0 and box.offline_since is None
    assert server.paths() == ["/api/report", "/api/report", "/api/report", "/api/v2/traceroute", "/api/report"]
    assert [b["ts"] for _, _, b, _ in server.requests] == [190.0, 100.0, 110.0, 120.0, 100.0]
    disconnect = server.requests[-1][2]["events"][0]
    assert disconnect["category"] == "disconnect" and disconnect["severity"] == "critical"
    assert disconnect["detail"]["duration_s"] == 90.0
    box.close()


def test_rejected_payload_is_dropped(make_core, server, tmp_path):
    box = Outbox(tmp_path / "o.db")
    server.status["/api/report"] = 422
    core = make_core(outbox=box)
    assert core.deliver({"ts": 1.0, "events": []}) is None
    assert box.count() == 0 and box.offline_since is None
    box.close()


def test_wrong_token_is_buffered_not_dropped(make_core, server, tmp_path):
    box = Outbox(tmp_path / "o.db")
    server.status["/api/report"] = 401
    logs = []
    core = make_core(outbox=box, logs=logs)
    core.cycle()
    core.cycle()
    assert box.count() == 2 and core.status["server"] == "auth"
    assert sum("Agent-Token" in m for m in logs) == 1  # Hinweis nur einmal
    server.status.clear()
    core.cycle()
    assert box.count() == 0 and core.status["server"] == "ok"
    box.close()


# --------------------------------------------------------------------------- Befehlskanal (F3)

def test_traceroute_command_from_report_response(make_core, server):
    traced = []
    core = make_core(trace_fn=lambda t: traced.append(t) or HOPS)
    server.next_commands = [{"id": 17, "kind": "traceroute", "payload": {"target": "9.9.9.9", "trigger": "mark"},
                             "created_ts": 1.0}]
    core.cycle()
    assert wait_for(lambda: server.bodies("/api/v2/traceroute"))
    body = server.bodies("/api/v2/traceroute")[0]
    assert traced == ["9.9.9.9"]
    assert body["trigger"] == "command" and body["command_id"] == 17 and body["target"] == "9.9.9.9"
    assert body["hops"] == HOPS and body["device_name"] == "PC-Test"
    assert wait_for(lambda: (core.status["last_traceroute"] or {}).get("id") == 42)
    assert core.status["commands_total"] == 1 and core.status["last_command"]["kind"] == "traceroute"


def test_traceroute_command_default_target_and_duplicates(make_core, server):
    traced = []
    core = make_core(trace_fn=lambda t: traced.append(t) or HOPS)
    cmd = {"id": 5, "kind": "traceroute", "payload": {}, "created_ts": 1.0}
    core.handle_command(cmd)
    core.handle_command(cmd)  # doppelt ausgeliefert -> nur einmal
    assert wait_for(lambda: len(server.bodies("/api/v2/traceroute")) == 1)
    time.sleep(0.05)
    assert traced == ["1.1.1.1"]


def test_traceroute_command_with_bad_target_is_rejected(make_core, server):
    core = make_core(trace_fn=lambda t: pytest.fail("darf nicht laufen"))
    core.handle_command({"id": 6, "kind": "traceroute", "payload": {"target": "-w 1 x"}, "created_ts": 1.0})
    assert server.paths() == ["/api/v2/agent/commands/6/result"]
    assert server.requests[0][2] == {"device_name": "PC-Test", "result": {"ok": False, "error": "Ungültiges Ziel"}}


def test_unknown_command_is_answered(make_core, server):
    make_core().handle_command({"id": 7, "kind": "reboot", "payload": {}, "created_ts": 1.0})
    assert server.requests[0][1] == "/api/v2/agent/commands/7/result"
    assert server.requests[0][2]["result"]["ok"] is False


def test_measure_now_wakes_loop_and_reports_result(make_core, server):
    core = make_core()
    server.next_commands = [{"id": 8, "kind": "measure_now", "payload": {}, "created_ts": 1.0}]
    core.cycle()
    assert core.wake.is_set()
    assert not server.bodies("/api/v2/agent/commands/8/result")
    core.cycle()  # der vorgezogene Durchlauf
    result = server.bodies("/api/v2/agent/commands/8/result")
    assert result and result[0]["result"]["ok"] is True and result[0]["result"]["measurements"] == 3


def test_wait_next_returns_early_on_wake(make_core):
    core = make_core()
    threading.Timer(0.1, core.wake.set).start()
    t0 = time.time()
    core.wait_next(time.time(), 30)
    assert time.time() - t0 < 2


def test_poll_commands_between_reports(make_core, server, monkeypatch):
    monkeypatch.setattr(measure_core, "COMMAND_POLL_SECONDS", 0.05)
    core = make_core()
    core.cycle()
    server.next_commands = [{"id": 9, "kind": "measure_now", "payload": {}, "created_ts": 1.0}]
    core.wait_next(time.time(), 5)  # Abfrage liefert measure_now -> wake beendet das Warten
    assert "/api/v2/agent/commands" in server.paths("GET")
    assert 9 in core._pending_measure


def test_poll_disabled_on_old_server(make_core, server):
    core = make_core()
    core.cycle()
    server.status["/api/v2/agent/commands"] = 404
    core.poll_commands()
    core.poll_commands()
    assert server.paths("GET").count("/api/v2/agent/commands") == 1


# --------------------------------------------------------------------------- Traceroute bei Auffälligkeit (F2)

def test_anomaly_trace_only_for_internet_targets_with_cooldown(make_core, server, monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"192.168.1.1": 2, "1.1.1.1": 2}))
    traced = []
    core = make_core(trace_fn=lambda t: traced.append(t) or HOPS)
    core.cycle()
    assert wait_for(lambda: len(server.bodies("/api/v2/traceroute")) == 1)
    core.cycle()  # Sperrzeit: keine zweite Traceroute
    time.sleep(0.1)
    assert traced == ["1.1.1.1"]
    body = server.bodies("/api/v2/traceroute")[0]
    assert body["trigger"] == "anomaly" and "command_id" not in body
    events = server.bodies("/api/report")[0]["events"]
    assert {e["detail"]["target_label"] for e in events} == {"Gateway", "Internet-1"}
    assert all("traceroute" not in e["detail"] for e in events)  # keine Rohtexte mehr im Ereignis


def test_anomaly_trace_can_be_disabled(make_core, server, monkeypatch):
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"1.1.1.1": 2}))
    cfg = make_cfg()
    cfg["anomaly"]["traceroute_on_anomaly"] = False
    make_core(cfg=cfg, trace_fn=lambda t: pytest.fail("aus")).cycle()
    time.sleep(0.05)
    assert not server.bodies("/api/v2/traceroute")


def test_failed_trace_still_reports(make_core, server):
    def broken(target):
        raise RuntimeError("tracert fehlt")
    core = make_core(trace_fn=broken)
    core.start_trace("1.1.1.1", "manual").result(timeout=3)
    body = server.bodies("/api/v2/traceroute")[0]
    assert body["hops"] == [] and body["trigger"] == "manual"
    assert core.status["last_traceroute"]["ok"] is False


# --------------------------------------------------------------------------- Marker am Agent

def test_mark_now_falls_back_to_v1_and_traces_locally(make_core, server):
    server.status["/api/v2/mark"] = 501
    core = make_core()
    core.mark_now("ruckelt")
    assert wait_for(lambda: server.bodies("/api/v2/traceroute"))
    assert server.bodies("/api/mark")[0]["note"] == "PC-Test: ruckelt"
    assert server.bodies("/api/v2/traceroute")[0]["trigger"] == "manual"
    assert core.wake.is_set()


def test_mark_now_lets_server_dispatch_trace(make_core, server):
    server.mark_commands = [33]
    core = make_core(trace_fn=lambda t: pytest.fail("Server übernimmt"))
    core.mark_now()
    assert server.bodies("/api/v2/mark")[0] == {"note": "Am Agent markiert", "device_name": "PC-Test"}
    time.sleep(0.05)
    assert not server.bodies("/api/v2/traceroute")


# --------------------------------------------------------------------------- Ablauf

def test_run_and_stop(make_core, server):
    core = make_core()
    t = threading.Thread(target=core.run)
    t.start()
    assert wait_for(lambda: server.bodies("/api/report"))
    core.stop()
    t.join(3)
    assert not t.is_alive() and core.status["running"] is False


def test_cycle_error_does_not_stop_loop(make_core, server, monkeypatch):
    calls = {"n": 0}

    def flaky(ip, count=8):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise RuntimeError("kaputt")
        return {"sent": 4, "received": 4, "avg_latency_ms": 1.0, "jitter_ms": 0.1, "rtts": []}

    monkeypatch.setattr(agent_mod, "ping_host", flaky)
    cfg = make_cfg(report_interval_seconds=0.1)
    core = make_core(cfg=cfg)
    t = threading.Thread(target=core.run)
    t.start()
    assert wait_for(lambda: server.bodies("/api/report"))
    core.stop()
    t.join(3)


def test_event_message_without_answer_has_no_none(monkeypatch):
    """Gesamtprobe P10-C: bei 100 % Verlust stand 'Jitter None ms, Latenz None ms' in der Meldung."""
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({"192.0.2.1": 4, "1.1.1.1": 2}))
    cfg = make_cfg()
    _, ev = agent_mod._measure("Internet-2", "192.0.2.1", cfg)
    assert "None" not in ev["message"] and "keine Antwort" in ev["message"]
    assert ev["severity"] == "critical" and ev["detail"]["jitter_ms"] is None
    _, ev = agent_mod._measure("Internet-1", "1.1.1.1", cfg)
    assert "Jitter 1.0 ms, Latenz 5.0 ms" in ev["message"]


# --------------------------------------------------------------------------- Aufträge begrenzen

def test_duplicate_running_trace_not_started_twice(make_core, server):
    import threading
    release = threading.Event()
    started = []

    def slow(target):
        started.append(target)
        release.wait(3)
        return HOPS
    core = make_core(trace_fn=slow)
    core.handle_command({"id": 101, "kind": "traceroute", "payload": {"target": "1.1.1.1"}})
    core.handle_command({"id": 102, "kind": "traceroute", "payload": {"target": "1.1.1.1"}})
    assert server.bodies("/api/v2/agent/commands/102/result")[0]["result"]["ok"] is False
    assert core.start_trace("1.1.1.1", "manual") is None
    release.set()
    wait_for(lambda: not core._tracing)
    assert started == ["1.1.1.1"]


def test_trace_queue_capped(make_core, server):
    import threading
    import agent as agent_mod
    release = threading.Event()
    core = make_core(trace_fn=lambda t: (release.wait(3), HOPS)[1])
    for i in range(agent_mod.MAX_TRACE_QUEUE):
        assert core.start_trace(f"10.0.0.{i + 1}", "manual") is not None
    assert core.start_trace("10.0.1.1", "manual") is None
    release.set()
    wait_for(lambda: not core._tracing)


def test_measure_now_queue_capped(make_core, server):
    import agent as agent_mod
    core = make_core()
    for i in range(agent_mod.MAX_PENDING_MEASURE + 3):
        core.handle_command({"id": 200 + i, "kind": "measure_now", "payload": {}})
    assert len(core._pending_measure) == agent_mod.MAX_PENDING_MEASURE
    assert server.bodies(f"/api/v2/agent/commands/{200 + agent_mod.MAX_PENDING_MEASURE}/result")


def test_rate_limited_token_is_buffered_not_dropped(make_core, server, tmp_path):
    box = Outbox(tmp_path / "o.db")
    server.status["/api/report"] = 429
    core = make_core(outbox=box)
    core.cycle()
    assert box.count() == 1 and core.status["server"] == "auth"
    server.status.clear()
    core.cycle()
    assert box.count() == 0
    box.close()
