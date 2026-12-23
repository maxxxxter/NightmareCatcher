"""Größenlimits: Body (413), Felder von Traceroute, Ereignis-detail, Auftragsergebnis."""
import json


def _report(n_events=50, msg_len=2000, detail_len=3500):
    ev = {"severity": "warning", "category": "jitter", "message": "ü" * msg_len,
          "detail": {"x": "ä" * detail_len}}
    return {"device_name": "PC", "floor": "EG", "ts": 0,
            "measurements": [{"target_label": "Gateway" * 10, "target_ip": "1" * 200, "sent": 8, "received": 8,
                              "avg_latency_ms": 1.0, "jitter_ms": 1.0}] * 50,
            "events": [ev] * n_events}


def test_largest_valid_report_fits_under_limit(clients):
    """Größter gültiger Report (auch so, wie der Agent ihn aus dem Zwischenspeicher
    nachliefert: httpx kodiert mit ensure_ascii) passt unter das Report-Limit."""
    from nc.core.security import body_limit
    remote, _ = clients
    body = _report()
    size = len(json.dumps(body).encode())
    assert 512 * 1024 < size < body_limit("/api/report")
    detail_ok = {"x": "a" * 4000}
    body["events"] = [{**body["events"][0], "detail": detail_ok}] * 50
    assert remote.post("/api/report", json=body).status_code == 200


def test_oversized_body_rejected(clients):
    remote, _ = clients
    big = b'{"device_name": "PC", "x": "' + b"a" * (2 * 1024 * 1024 + 10) + b'"}'
    r = remote.post("/api/report", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    r = remote.post("/api/v2/traceroute", content=b"a" * (513 * 1024), headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.headers["x-frame-options"] == "DENY"


def test_chunked_body_without_length_rejected(clients):
    remote, _ = clients

    def gen():
        for _ in range(600):
            yield b"a" * 1024
    r = remote.post("/api/v2/traceroute", content=gen(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_event_detail_limited(clients):
    remote, _ = clients
    body = _report(n_events=1, msg_len=10, detail_len=5000)
    assert remote.post("/api/report", json=body).status_code == 422


def test_traceroute_field_limits(clients):
    remote, _ = clients
    base = {"device_name": "PC", "target": "1.1.1.1"}
    assert remote.post("/api/v2/traceroute", json={**base, "hops": [{"hop": 1, "ip": "1" * 65}]}).status_code == 422
    assert remote.post("/api/v2/traceroute", json={**base, "hops": [{"hop": 1, "host": "h" * 256}]}).status_code == 422
    assert remote.post("/api/v2/traceroute", json={**base, "hops": [{"hop": 1, "rtt_ms": [1.0] * 11}]}).status_code == 422
    hops = [{"hop": i % 64 + 1, "ip": "10.0.0.1"} for i in range(65)]
    assert remote.post("/api/v2/traceroute", json={**base, "hops": hops}).status_code == 422
    ok = [{"hop": i + 1, "ip": "2001:db8::1", "host": "h" * 255, "rtt_ms": [1.0, None, 2.0]} for i in range(64)]
    assert remote.post("/api/v2/traceroute", json={**base, "hops": ok}).status_code == 200


def test_command_result_limited(clients):
    from nc.db import repo_agent_commands
    remote, _ = clients
    cid = repo_agent_commands.create("PC", "measure_now", {})
    r = remote.post(f"/api/v2/agent/commands/{cid}/result", json={"device_name": "PC", "result": {"x": "a" * 5000}})
    assert r.status_code == 422
    assert remote.post(f"/api/v2/agent/commands/{cid}/result",
                       json={"device_name": "PC", "result": {"ok": True}}).status_code == 200
