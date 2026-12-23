import time

import httpx
from nc.bridge import context, prometheus
from nc.db import repo_wan_context


def test_context_prefers_fresh_speed_monitor_then_gateway(nc_db):
    now = time.time()
    assert context.current(now) is None
    repo_wan_context.insert("unifi_gateway", ts=now - 30, up=True, latency_ms=11)
    assert context.current(now)["source"] == "unifi_gateway"
    repo_wan_context.insert("speed_monitor", ts=now - 20, up=True, latency_ms=9, down_bps=1e9)
    c = context.current(now)
    assert c["source"] == "speed_monitor" and c["up_source"] == "speed_monitor"
    # Speed-Monitor veraltet (> 120 s), Gateway noch frisch (< 600 s) -> Gateway
    assert context.current(now + 300)["source"] == "unifi_gateway"
    # beide veraltet -> nichts
    assert context.current(now + 1000) is None


def test_context_webhook_overrides_up_when_newer(nc_db):
    now = time.time()
    repo_wan_context.insert("speed_monitor", ts=now - 20, up=True, latency_ms=9)
    repo_wan_context.insert("webhook", ts=now - 5, up=False)
    c = context.current(now)
    assert c["up"] is False and c["up_source"] == "webhook" and c["latency_ms"] == 9


def test_status_endpoint(clients, set_settings):
    set_settings(bridge_enabled=True, bridge_prom_url="http://sm:9877/metrics", bridge_webhook_token="x1")
    remote, _ = clients
    d = remote.get("/api/v2/bridge/status").json()
    assert d["enabled"] and d["prom_configured"] and d["webhook_token_set"]
    assert d["prometheus"]["last_ok_ts"] is None and d["wan_context"] is None
    assert "x1" not in str(d)


def test_test_endpoint_admin_only_and_works(clients, monkeypatch):
    remote, local = clients
    assert remote.post("/api/v2/bridge/test", json={"url": "http://sm/metrics"}).status_code in (401, 403)

    real = httpx.AsyncClient

    def fake_client(*a, **kw):
        kw["transport"] = httpx.MockTransport(
            lambda r: httpx.Response(200, text='udm_wan_up{wan="WAN1"} 1\nudm_wan_latency_ms{wan="WAN1"} 8\n'))
        return real(*a, **kw)
    monkeypatch.setattr(prometheus.httpx, "AsyncClient", fake_client)
    d = local.post("/api/v2/bridge/test", json={"url": "http://sm/metrics"}).json()
    assert d["ok"] is True and d["wan"] == "WAN1" and d["values"]["latency_ms"] == 8.0
    d = local.post("/api/v2/bridge/test", json={}).json()
    assert d["ok"] is False


def test_loop_registered():
    from nc.core.registry import REGISTRY
    assert "bridge_prometheus" in REGISTRY.loops
