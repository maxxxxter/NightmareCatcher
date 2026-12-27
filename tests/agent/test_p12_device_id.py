"""Agent mit fester Geräte-ID (P12): Server misst denselben PC schon selbst."""
import json
import time

import httpx

import agent as agent_mod
import status_view
from agent import AgentCore, build_targets
from conftest import make_cfg

DEV = "nc1-" + "e" * 24


class DupServer:
    def __init__(self, duplicate=True):
        self.duplicate = duplicate
        self.requests = []

    def handler(self, request):
        body = json.loads(request.content) if request.content else {}
        self.requests.append((request.method, request.url.path, body))
        if request.url.path == "/api/report":
            return httpx.Response(200, json={"status": "duplicate" if self.duplicate else "ok", "commands": []})
        if request.url.path == "/api/v2/traceroute":
            return httpx.Response(200, json={"id": 0})
        return httpx.Response(200, json={"commands": []})


def ping(ip, count=8):
    return {"sent": count, "received": count, "avg_latency_ms": 2.0, "jitter_ms": 0.5, "rtts": []}


def make(server, monkeypatch, logs, **kw):
    monkeypatch.setattr(agent_mod, "ping_host", ping)
    cfg = make_cfg()
    return AgentCore(cfg, build_targets(cfg), httpx.Client(transport=httpx.MockTransport(server.handler)),
                     log=logs.append, wlan_fn=lambda: None, mac_fn=None,
                     trace_fn=lambda t: [], **kw)


def test_reports_carry_device_id(monkeypatch):
    srv, logs = DupServer(duplicate=False), []
    core = make(srv, monkeypatch, logs, device_id=DEV)
    core.cycle()
    assert srv.requests[0][2]["device_id"] == DEV
    assert core.snapshot()["server"] == "ok" and core.snapshot()["device_id"] == DEV
    core.close()


def test_duplicate_answer_is_shown_once_and_stops_polling(monkeypatch):
    srv, logs = DupServer(), []
    core = make(srv, monkeypatch, logs, device_id=DEV)
    core.cycle()
    core.cycle()
    snap = core.snapshot()
    assert snap["server"] == "duplicate"
    assert sum("misst diesen PC schon selbst" in m for m in logs) == 1
    assert not core.can_poll()
    since = snap["server_since"]
    # eine Traceroute ändert den Zustand nicht zurück auf "ok"
    core.start_trace("1.1.1.1", "manual").result(2)
    assert core.snapshot()["server"] == "duplicate" and core.snapshot()["server_since"] == since
    assert status_view.chip({**core.snapshot(), "running": True})[1] == "warning"
    assert status_view.server_lines(core.snapshot())[0][2] == "warning"
    # Server misst nicht mehr selbst: wieder normal
    srv.duplicate = False
    time.sleep(0.01)
    core.cycle()
    assert core.snapshot()["server"] == "ok" and core.can_poll()
    core.close()
