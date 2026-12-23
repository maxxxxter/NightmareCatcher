"""Paket p10-d1: Dispatcher-Funde (Zurückhalten, Stufe, Baseline, Mail-Cooldown) und MQTT-Stufe."""
import time

import pytest


def test_mqtt_state_uses_real_incident_level(notify_db):
    from nc.db import repo_incidents
    from nc.notify import mqtt
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    inc = repo_incidents.open_incident("Switch EG weg", "device_offline", 0.9, {"level": "critical"})
    assert mqtt.build_state(s)["status"] == "critical"
    repo_incidents.update(inc, confidence=0.5)          # "Möglicherweise" -> wie Übersicht nur warning
    assert mqtt.build_state(s)["status"] == "warning"


@pytest.fixture()
def ntfy(fake_http, notify_db):
    from nc.diagnosis import engine
    from nc.settings import store
    engine.reset()
    store.update({"notify_ntfy_enabled": True, "notify_ntfy_url": fake_http.url, "notify_ntfy_topic": "t",
                  "notify_min_severity": "warning", "notify_bundle_minutes": 0})
    yield fake_http
    engine.reset()


def _d():
    from nc.notify import dispatcher
    return dispatcher.DISPATCHER


def _emit(sev="warning", cat="jitter", msg="PC-A: Jitter 40 ms", device_name="PC-A", **kw):
    from nc.core.events import emit
    return emit("agent", sev, cat, msg, device_name=device_name, **kw)


# --------------------------------------------------------------------------- 7. Zurückhalten

def test_follow_up_event_of_notified_incident_not_sent_again(ntfy):
    from nc.db import repo_incidents
    now = time.time()
    inc = repo_incidents.open_incident("WLAN EG gestört", "common_floor", 0.8, {"level": "warning"})
    msg = _d().step(now)
    assert msg.incident_id == inc and len(ntfy.requests) == 1
    e = _emit(ts=now + 5)                               # Folge-Ereignis, Diagnose ordnet es erst später zu
    assert _d().step(now + 5) is None
    repo_incidents.attach_events(inc, [e])              # nächste Diagnose-Runde
    assert _d().step(now + 5 + 35) is None
    assert len(ntfy.requests) == 1 and _d().suppressed == 1


def test_loose_event_joins_incident_opened_by_next_round(ntfy):
    from nc.db import repo_incidents
    now = time.time()
    _d().step(now)
    e = _emit(ts=now)
    assert _d().step(now + 1) is None
    inc = repo_incidents.open_incident("WLAN EG gestört", "common_floor", 0.8, {"level": "warning"})
    repo_incidents.attach_events(inc, [e])
    msg = _d().step(now + 30)
    assert msg.incident_id == inc and msg.title == "Störung: WLAN EG gestört" and "Jitter 40 ms" in msg.body
    assert _d().step(now + 40) is None and len(ntfy.requests) == 1


def test_loose_event_released_after_completed_diagnosis_round(ntfy, monkeypatch):
    from nc.diagnosis import engine
    now = time.time()
    _d().step(now)
    _emit(ts=now)
    assert _d().step(now + 1) is None
    monkeypatch.setattr(engine, "last_cycle_started_ts", now + 2)     # Runde nach der Ankunft gelaufen
    msg = _d().step(now + 6)
    assert msg is not None and msg.title == "PC-A: Jitter 40 ms"


def test_critical_loose_event_waits_at_most_40_s(ntfy):
    from nc.notify import dispatcher
    assert dispatcher.CRITICAL_MAX_DELAY <= 40 and dispatcher.LOOSE_HOLD_SECONDS >= 35
    now = time.time()
    _d().step(now)
    _emit(sev="critical", cat="disconnect", msg="PC-A: Verbindung weg")
    assert _d().step(now + 5) is None
    msg = _d().step(now + 5 + dispatcher.CRITICAL_MAX_DELAY)
    assert msg is not None and msg.severity == "critical"


# --------------------------------------------------------------------------- 8. Stufe level/severity

def test_incident_escalation_notified_once_with_min_critical(ntfy):
    from nc.db import repo_incidents
    from nc.settings import store
    store.update({"notify_min_severity": "critical"})
    now = time.time()
    _d().step(now)
    inc = repo_incidents.open_incident("Uplink Switch EG", "uplink_saturated", 0.8, {"level": "warning"})
    assert _d().step(now + 5) is None
    repo_incidents.update(inc, scope={"level": "critical"})
    msg = _d().step(now + 35)
    assert msg is not None and msg.incident_id == inc and msg.severity == "critical"
    assert _d().step(now + 70) is None and len(ntfy.requests) == 1


def test_incident_severity_reads_scope_level(ntfy):
    from nc.db import repo_incidents
    from nc.settings import store
    store.update({"notify_min_severity": "critical"})
    _d().step()
    repo_incidents.open_incident("Switch EG offline", "device_offline", 0.9, {"level": "critical"})
    assert _d().step().severity == "critical"


# --------------------------------------------------------------------------- 9. Baseline beim Start

def test_incident_opened_in_first_round_after_start_is_notified(ntfy):
    from nc.db import repo_incidents
    from nc.diagnosis import engine
    from nc.notify import dispatcher
    now = time.time()
    old = repo_incidents.open_incident("Altfall", scope={"level": "warning", "last_seen_ts": now},
                                     opened_ts=now - 3600)
    dispatcher.reset()                                  # Neustart
    engine.reset()
    engine.run_cycle()                                  # erste Runde nach dem Start merkt sich die offenen Fälle
    # ... und öffnet einen Fall mit Beginn in der Vergangenheit (Befund seit 5 min)
    new = repo_incidents.open_incident("Neu seit 5 min", scope={"level": "warning"}, opened_ts=now - 300)
    msg = _d().step()
    assert msg is not None and msg.incident_id == new
    assert old in _d().notified and len(ntfy.requests) == 1
