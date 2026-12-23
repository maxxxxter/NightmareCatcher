"""Dispatcher: Filter, Bündelung, Störungsfälle, Ruhezeit, Fehler - gegen eine lokale ntfy-Attrappe."""
import time

import pytest


@pytest.fixture()
def ntfy(fake_http, notify_db):
    from nc.settings import store
    store.update({"notify_ntfy_enabled": True, "notify_ntfy_url": fake_http.url, "notify_ntfy_topic": "t",
                  "notify_min_severity": "warning", "notify_bundle_minutes": 5})
    return fake_http


def _d():
    from nc.notify import dispatcher
    return dispatcher.DISPATCHER


def _emit(sev="critical", cat="disconnect", msg="Notebook-Marc: Verbindung weg", **kw):
    from nc.core.events import emit
    return emit("agent", sev, cat, msg, device_name=kw.pop("device_name", "Notebook-Marc"), **kw)


HOLD = 35        # dispatcher.LOOSE_HOLD_SECONDS: lose Ereignisse warten eine Diagnose-Runde ab


def _settle(now=None):
    """Ein Tick und, falls nötig, einer nach Ablauf der Haltezeit für lose Ereignisse."""
    now = now if now is not None else time.time()
    msg = _d().step(now)
    return msg if msg is not None else _d().step(now + HOLD)


def _log(status=None):
    from nc.db import repo_notify_log
    return [e for e in repo_notify_log.recent(100) if status is None or e["status"] == status]


def test_single_event_sent_after_one_diagnosis_round(ntfy):
    now = time.time()
    _emit()
    assert _d().step(now) is None and ntfy.requests == []   # wartet auf die Zuordnung zu einem Fall
    assert _d().step(now + 30) is None
    msg = _d().step(now + HOLD)
    assert msg is not None and msg.title == "Notebook-Marc: Verbindung weg"
    assert len(ntfy.requests) == 1 and ntfy.requests[0]["json"]["priority"] == 5
    assert _log("sent")[0]["channel"] == "ntfy"


def test_below_min_severity_and_markers_ignored(ntfy):
    _emit(sev="info", cat="wifi_quality", msg="nur Hinweis")
    _emit(sev="critical", cat="user_marker", msg="Marker", device_name=None)
    assert _settle() is None and ntfy.requests == []


def test_bundling_after_first_message(ntfy):
    now = time.time()
    _emit(msg="erstes")
    assert _settle(now) is not None                     # Versand bei now + HOLD
    _emit(sev="warning", cat="jitter", msg="zweites")
    _emit(sev="warning", cat="packet_loss", msg="drittes")
    assert _d().step(now + 60) is None                  # im Bündel-Fenster
    assert _d().step(now + 60 + HOLD) is None
    msg = _d().step(now + HOLD + 5 * 60 + 1)
    assert msg.title == "2 Auffälligkeiten" and "zweites" in msg.body and "drittes" in msg.body
    assert msg.severity == "warning" and len(ntfy.requests) == 2


def test_bundle_zero_sends_each_tick(ntfy):
    from nc.settings import store
    store.update({"notify_bundle_minutes": 0})
    now = time.time()
    _emit(msg="a")
    _settle(now)
    _emit(msg="b")
    _d().step(now + 5)
    assert _d().step(now + 5 + HOLD) is not None and len(ntfy.requests) == 2


def test_incident_reported_once_then_resolved(ntfy):
    from nc.db import repo_incidents
    now = time.time()
    e1 = _emit(sev="warning", cat="wifi_congestion", msg="Kanal 6 zu 78 %", device_name="AP 1.OG")
    inc = repo_incidents.open_incident("AP 1.OG, Kanal 6 überlastet", "wifi_congestion", 0.8)
    repo_incidents.attach_events(inc, [e1])
    msg = _d().step(now)
    assert msg.title == "Störung: AP 1.OG, Kanal 6 überlastet" and msg.incident_id == inc
    assert "Sicherheit 80 %" in msg.body
    # Weitere Ereignisse desselben Falls lösen nichts aus
    e2 = _emit(sev="critical", cat="wifi_congestion", msg="Kanal 6 zu 95 %", device_name="AP 1.OG")
    repo_incidents.attach_events(inc, [e2])
    assert _d().step(now + 600) is None
    repo_incidents.close(inc, closed_ts=now + 900)
    msg = _d().step(now + 1200)
    assert msg.title.startswith("Behoben: AP 1.OG") and "nach 15 min" in msg.body and msg.severity == "info"
    assert "1 weitere Ereignisse" in msg.body
    assert len(ntfy.requests) == 2
    assert _log("sent")[0]["incident_id"] == inc


def test_new_incident_without_own_event(ntfy):
    from nc.db import repo_incidents
    _d().step()                                         # Grundlinie ohne offene Fälle
    inc = repo_incidents.open_incident("Switch EG Uplink ausgelastet", scope={"severity": "critical"})
    msg = _d().step()
    assert msg and msg.incident_id == inc and msg.severity == "critical"


def test_incidents_open_at_start_not_repeated_but_resolution_sent(ntfy):
    from nc.db import repo_incidents
    from nc.notify import dispatcher
    inc = repo_incidents.open_incident("Altfall", scope={"severity": "critical"}, opened_ts=time.time() - 60)
    dispatcher.reset()                                  # wie ein Neustart des Servers
    assert _d().step() is None
    repo_incidents.close(inc)
    assert _d().step().title == "Behoben: Altfall"


def _hhmm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def test_quiet_hours_hold_and_summarize(ntfy):
    from nc.settings import store
    now = time.time()
    store.update({"notify_quiet_hours_start": _hhmm(now - 3600), "notify_quiet_hours_end": _hhmm(now + 3600),
                  "notify_quiet_critical": False})
    _emit(msg="nachts")
    assert _settle(now) is None and ntfy.requests == []
    store.update({"notify_quiet_hours_start": _hhmm(now + 3600), "notify_quiet_hours_end": _hhmm(now + 7200)})
    msg = _d().step(now + HOLD + 10)
    assert msg.kind == "quiet_summary" and "Während der Ruhezeit" in msg.body and "nachts" in msg.body


def test_quiet_hours_critical_breaks_through(ntfy):
    """notify_quiet_critical (Standard an): Kritisches sofort, Warnungen gesammelt danach."""
    from nc.db import repo_incidents
    from nc.settings import store
    now = time.time()
    store.update({"notify_quiet_hours_start": _hhmm(now - 3600), "notify_quiet_hours_end": _hhmm(now + 3600)})
    _emit(sev="warning", cat="jitter", msg="nur wackelig")
    _emit(sev="critical", msg="ganz weg")
    msg = _settle(now)                                  # kritisch: höchstens 40 s Verzögerung
    assert msg is not None and msg.severity == "critical" and msg.kind != "quiet_summary"
    assert "ganz weg" in msg.body and "nur wackelig" not in msg.body and "trotz Ruhezeit" in msg.body
    assert _d().step(now + 600) is None and len(ntfy.requests) == 1      # Warnung bleibt liegen
    # kritischer Störungsfall bricht ebenfalls durch und wird danach nicht wiederholt
    inc = repo_incidents.open_incident("Switch EG weg", scope={"severity": "critical"})
    msg = _d().step(now + 620)
    assert msg.incident_id == inc and len(ntfy.requests) == 2
    store.update({"notify_quiet_hours_start": _hhmm(now + 7200), "notify_quiet_hours_end": _hhmm(now + 9000)})
    msg = _d().step(now + 700)
    assert msg.kind == "quiet_summary" and "nur wackelig" in msg.body and "Switch EG weg" not in msg.body


def test_dashboard_url_links_message(ntfy):
    from nc.db import repo_incidents
    from nc.notify import channels
    from nc.settings import store
    _emit(msg="ohne Link")
    msg = _settle(time.time())
    assert msg.url is None and "Dashboard:" not in msg.body and "click" not in ntfy.requests[-1]["json"]
    store.update({"notify_dashboard_url": "http://192.168.1.10:8000/", "notify_bundle_minutes": 0})
    inc = repo_incidents.open_incident("Uplink voll", scope={"severity": "critical"})
    msg = _d().step(time.time() + HOLD + 10)
    assert msg.url == f"http://192.168.1.10:8000/#/incidents/{inc}"
    assert msg.url in msg.body and ntfy.requests[-1]["json"]["click"] == msg.url
    assert channels.webhook_payload(msg)["url"] == msg.url
    store.update({"notify_dashboard_url": "javascript:alert(1)"})
    _emit(msg="kein gültiger Link")
    assert _settle(time.time() + HOLD + 20).url is None


def test_failure_logged_and_reported_once(ntfy):
    from nc.db import repo_events
    ntfy.status = 500
    _emit()
    _settle()
    assert _log("failed")[0]["channel"] == "ntfy"
    fails = [e for e in repo_events.recent(50) if e["category"] == "notify_failed"]
    assert len(fails) == 1
    # notify_failed löst selbst keine Benachrichtigung aus
    ntfy.status = 200
    assert _settle(time.time() + 3600) is None


def test_mail_channel_respects_cooldown(notify_db, monkeypatch):
    from nc.notify import mailer
    from nc.settings import store
    store.update({"mail_enabled": True, "mail_instant_alerts": True, "mail_smtp_host": "smtp.example.invalid",
                  "notify_bundle_minutes": 0, "mail_instant_cooldown_minutes": 15})
    sent = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, subject, body: sent.append((subject, body)))
    now = time.time()
    _emit(msg="eins", ts=now)
    _settle(now)
    _emit(msg="zwei", ts=now + 30)
    _d().step(now + 30)
    _d().step(now + 30 + HOLD)
    assert len(sent) == 1 and sent[0][0] == "NightmareCatcher: eins"
    assert _log("suppressed")[0]["channel"] == "mail"


def test_backfilled_agent_event_is_notified(notify_db, monkeypatch):
    """Nachgelieferte Agent-Meldungen mit altem Zeitstempel lösen trotzdem eine Meldung aus
    (ersetzt den v1.4-Test für den alten Sofort-Alarm-Loop)."""
    from nc.notify import mailer
    from nc.settings import store
    store.update({"mail_enabled": True, "mail_instant_alerts": True, "mail_smtp_host": "smtp.example.invalid"})
    sent = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, subject, body: sent.append(body))
    _emit(msg="Diagnose-Server 120 s nicht erreichbar", ts=time.time() - 600)
    _settle()
    assert len(sent) == 1 and "nicht erreichbar" in sent[0]


def test_several_channels_one_failing(fake_http, notify_db, monkeypatch):
    from nc.notify import channels
    from nc.settings import store
    monkeypatch.setattr(channels, "TELEGRAM_API", "http://127.0.0.1:9")    # nichts lauscht
    store.update({"notify_webhook_enabled": True, "notify_webhook_url": fake_http.url,
                  "notify_telegram_enabled": True, "notify_telegram_bot_token": "1:x",
                  "notify_telegram_chat_id": "5"})
    _emit()
    _settle()
    assert len(fake_http.requests) == 1
    assert {(e["channel"], e["status"]) for e in _log()} == {("webhook", "sent"), ("telegram", "failed")}
