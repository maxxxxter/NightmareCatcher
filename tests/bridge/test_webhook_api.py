import pytest
from nc.db import repo_events, repo_wan_context

URL = "/api/v2/bridge/webhook"
BODY = {"title": "WAN1 ausgefallen", "message": "Umschaltung auf WAN2", "wan": "WAN1",
        "level": "critical", "content": {"since": 1}, "source": "udm-wan-speed-monitor", "extra": 1}


def test_webhook_refused_without_configured_token(clients):
    remote, _ = clients
    r = remote.post(URL, json=BODY)
    assert r.status_code == 403


@pytest.mark.parametrize("how", ["header", "bearer", "query"])
def test_webhook_token_variants(clients, set_settings, how):
    set_settings(bridge_webhook_token="geheim123")
    remote, _ = clients
    kw = {"json": BODY}
    url = URL
    if how == "header":
        kw["headers"] = {"X-NC-Token": "geheim123"}
    elif how == "bearer":
        kw["headers"] = {"Authorization": "Bearer geheim123"}
    else:
        url += "?token=geheim123"
    r = remote.post(url, **kw)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok"}
    ev = [e for e in repo_events.since(0) if e["category"] == "bridge_alert"]
    assert len(ev) == 1
    assert ev[0]["severity"] == "critical" and ev[0]["source"] == "bridge"
    assert ev[0]["message"] == "Speed-Monitor (WAN1): WAN1 ausgefallen - Umschaltung auf WAN2"
    assert repo_wan_context.latest("webhook")["up"] is False


def test_webhook_wrong_token_and_rate_limit(clients, set_settings):
    set_settings(bridge_webhook_token="geheim123")
    remote, _ = clients
    for _ in range(10):
        assert remote.post(URL, json=BODY, headers={"X-NC-Token": "falsch"}).status_code == 401
    assert remote.post(URL, json=BODY, headers={"X-NC-Token": "geheim123"}).status_code == 429


def test_webhook_rejects_bad_body(clients, set_settings):
    set_settings(bridge_webhook_token="t0ken")
    remote, _ = clients
    h = {"X-NC-Token": "t0ken"}
    assert remote.post(URL, content=b"[1,2]", headers={**h, "Content-Type": "application/json"}).status_code == 422
    assert remote.post(URL, content=b"{kaputt", headers={**h, "Content-Type": "application/json"}).status_code == 422
    big = {"message": "x" * 70000}
    assert remote.post(URL, json=big, headers=h).status_code == 413


def test_webhook_retry_is_deduplicated_and_recovery_sets_up(clients, set_settings):
    set_settings(bridge_webhook_token="t0ken")
    remote, _ = clients
    h = {"X-NC-Token": "t0ken"}
    remote.post(URL, json=BODY, headers=h)
    remote.post(URL, json=BODY, headers=h)
    assert len([e for e in repo_events.since(0) if e["category"] == "bridge_alert"]) == 1
    remote.post(URL, json={"title": "WAN1 wieder online", "level": "info", "wan": "WAN1"}, headers=h)
    assert repo_wan_context.latest("webhook")["up"] is True


def test_handle_level_mapping_and_neutral_message(nc_db):
    from nc.bridge import webhook
    assert webhook.map_level("WARN") == "warning"
    assert webhook.map_level("error") == "critical"
    assert webhook.map_level(None) == "info"
    assert webhook.map_level("komisch") == "info"
    res = webhook.handle({"title": "Volumen 80 % erreicht", "level": "warning"})
    assert res["up"] is None and res["severity"] == "warning"
    assert repo_wan_context.latest("webhook") is None
    assert webhook.detect_up("x", "", {"up": 0}) is False
    assert webhook.detect_up("Leitung wieder da", "", None) is True
    assert webhook.detect_up("Router offline", "", None) is False
