"""Kanäle gegen lokale HTTP-Attrappen."""
import pytest


@pytest.fixture()
def s(notify_db):
    from nc.settings import store
    return store.get_all(mask_secrets=False)


def _msg(**kw):
    from nc.notify.channels import Message
    return Message(**{"title": "Störung: AP 1.OG überlastet", "body": "20:14  Kanal 6 zu 78 % ausgelastet",
                      "severity": "critical", **kw})


def test_ntfy_json_publish(fake_http, s):
    from nc.notify import channels
    s.update(notify_ntfy_enabled=True, notify_ntfy_url=fake_http.url, notify_ntfy_topic="heimnetz",
             notify_ntfy_token="tk_123")
    assert channels.ntfy_configured(s)
    channels.ntfy_send(s, _msg())
    r = fake_http.requests[0]
    assert r["path"] == "/" and r["headers"]["authorization"] == "Bearer tk_123"
    assert r["json"]["topic"] == "heimnetz" and r["json"]["priority"] == 5
    assert r["json"]["title"] == "Störung: AP 1.OG überlastet" and r["json"]["tags"] == ["rotating_light"]


def test_ntfy_error_raises(fake_http, s):
    from nc.notify import channels
    fake_http.status = 403
    s.update(notify_ntfy_enabled=True, notify_ntfy_url=fake_http.url, notify_ntfy_topic="x")
    with pytest.raises(RuntimeError, match="403"):
        channels.ntfy_send(s, _msg())


def test_telegram_uses_bot_api_and_hides_token(fake_http, s, monkeypatch):
    from nc.notify import channels
    monkeypatch.setattr(channels, "TELEGRAM_API", fake_http.url)
    s.update(notify_telegram_enabled=True, notify_telegram_bot_token="123:SECRET", notify_telegram_chat_id="42")
    channels.telegram_send(s, _msg(body="x" * 5000))
    r = fake_http.requests[0]
    assert r["path"] == "/bot123:SECRET/sendMessage"
    assert r["json"]["chat_id"] == "42" and len(r["json"]["text"]) <= channels.TELEGRAM_MAX
    fake_http.status, fake_http.body = 401, b'{"ok": false, "description": "Unauthorized"}'
    with pytest.raises(RuntimeError) as exc:
        channels.telegram_send(s, _msg())
    assert "SECRET" not in str(exc.value) and "Unauthorized" in str(exc.value)


def test_gotify(fake_http, s):
    from nc.notify import channels
    s.update(notify_gotify_enabled=True, notify_gotify_url=fake_http.url + "/", notify_gotify_token="AbC")
    channels.gotify_send(s, _msg(severity="warning"))
    r = fake_http.requests[0]
    assert r["path"] == "/message" and r["headers"]["x-gotify-key"] == "AbC" and r["json"]["priority"] == 5


def test_webhook_payload_like_speed_monitor(fake_http, s):
    from nc.notify import channels
    s.update(notify_webhook_enabled=True, notify_webhook_url=fake_http.url + "/hook")
    ev = {"id": 7, "ts": 1.0, "severity": "critical", "category": "wifi_congestion", "device_name": "AP 1.OG",
          "floor": "1.OG", "message": "Kanal 6 zu 78 %", "detail": {"secret": 1}}
    channels.webhook_send(s, _msg(incident_id=3, events=[ev]))
    j = fake_http.requests[0]["json"]
    assert {"title", "message", "level", "content", "source"} <= set(j)
    assert j["source"] == "nightmarecatcher" and j["level"] == "critical" and j["incident_id"] == 3
    assert j["events"][0]["device_name"] == "AP 1.OG" and "detail" not in j["events"][0]


def test_unconfigured_channels_inactive(s):
    from nc.notify import channels
    assert channels.active(s) == []
    s.update(notify_ntfy_enabled=True)          # Thema fehlt
    s.update(mail_enabled=True, mail_instant_alerts=False, mail_smtp_host="smtp.example.invalid")
    assert channels.active(s) == []
    s.update(mail_instant_alerts=True)
    assert [c.name for c in channels.active(s)] == ["mail"]


def test_error_message_has_status_only():
    import httpx
    import pytest
    from nc.notify import channels
    r = httpx.Response(403, text="token=GEHEIM <html>boese</html>")
    with pytest.raises(RuntimeError) as e:
        channels._check(r, "ntfy")
    assert str(e.value) == "ntfy antwortet mit HTTP 403"
