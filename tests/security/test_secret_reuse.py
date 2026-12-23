"""Verbindungstests schicken gespeicherte Passwörter nicht an anderen Port bzw. ohne TLS."""
import pytest


@pytest.fixture()
def sent(monkeypatch):
    from nc.notify import mailer
    calls = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, subj, body: calls.append(dict(s)))
    return calls


def _store_mail():
    from nc.settings import store
    store.update({"mail_smtp_host": "smtp.example", "mail_smtp_port": 587, "mail_use_tls": True,
                  "mail_username": "u", "mail_password": "geheim", "mail_to": "a@b.de"})


@pytest.mark.parametrize("change,uses_saved", [
    ({}, True),
    ({"mail_smtp_port": 587}, True),
    ({"mail_smtp_port": "25"}, False),
    ({"mail_smtp_port": 2525}, False),
    ({"mail_use_tls": False}, False),
    ({"mail_use_tls": "nein"}, False),
    ({"mail_use_tls": True}, True),
])
def test_admin_test_mail(clients, sent, change, uses_saved):
    _, local = clients
    _store_mail()
    assert local.post("/api/v2/admin/test/mail", json=change).json()["success"] is True
    assert (sent[-1]["mail_password"] == "geheim") is uses_saved


def test_admin_test_mail_tls_switched_on_keeps_password(clients, sent):
    from nc.settings import store
    _, local = clients
    _store_mail()
    store.update({"mail_use_tls": False})
    local.post("/api/v2/admin/test/mail", json={"mail_use_tls": True})
    assert sent[-1]["mail_password"] == "geheim"


@pytest.mark.parametrize("change,uses_saved", [
    ({}, True),
    ({"mail_smtp_port": 25}, False),
    ({"mail_use_tls": False}, False),
])
def test_notify_test_mail(clients, sent, change, uses_saved, monkeypatch):
    from nc.api import notify
    _, local = clients
    _store_mail()
    seen = []
    monkeypatch.setattr(notify, "_merged", (lambda orig: lambda p, ch: seen.append(orig(p, ch)) or seen[-1])(
        notify._merged))
    local.post("/api/v2/notify/test", json={"channel": "mail", **change})
    assert seen and (seen[-1]["mail_password"] == "geheim") is uses_saved


def test_notify_mqtt_port_change_drops_password(nc_db):
    from nc.api import notify
    from nc.settings import store
    store.update({"mqtt_host": "broker", "mqtt_port": 1883, "mqtt_username": "u", "mqtt_password": "geheim"})
    assert notify._merged({}, "mqtt")["mqtt_password"] == "geheim"
    assert notify._merged({"mqtt_port": 8883}, "mqtt")["mqtt_password"] == ""
