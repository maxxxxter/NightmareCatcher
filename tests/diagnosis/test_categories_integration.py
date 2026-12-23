"""Kategorien im Zusammenspiel mit Diagnose und Ampel (Internet-Dauerping, Link-Geschwindigkeit)."""


def test_internet_ping_event_lands_in_internet_area(nc_db):
    from nc.core.events import emit
    from nc.diagnosis import health
    from nc.diagnosis.snapshot import build
    emit("server", "critical", "internet_ping_timeout", "Dauerping zu Internet (1.1.1.1): keine Antwort")
    areas = {a["area"]: a for a in health.areas(build())}
    assert areas["internet"]["level"] == "critical" and "zu Internet" in areas["internet"]["reason"]
    assert areas["lan"]["level"] != "critical"


def test_gateway_ping_event_stays_in_lan_area(nc_db):
    from nc.core.events import emit
    from nc.diagnosis import health
    from nc.diagnosis.snapshot import build
    emit("server", "critical", "ping_timeout", "Dauerping zu Gateway (192.168.1.1): keine Antwort")
    areas = {a["area"]: a for a in health.areas(build())}
    assert areas["lan"]["level"] == "critical"
    assert areas["internet"]["level"] != "critical"


def test_internet_ping_muted_by_monitor_ping(nc_db):
    from nc.core.events import emit
    from nc.diagnosis import health
    from nc.diagnosis.snapshot import build
    from nc.settings import store
    store.update({"monitor_ping": False})
    emit("server", "critical", "internet_ping_timeout", "Dauerping zu Internet (1.1.1.1): keine Antwort")
    areas = {a["area"]: a for a in health.areas(build())}
    assert areas["internet"]["level"] != "critical"


def test_notify_policy_respects_toggle_for_new_categories():
    from nc.notify.policy import event_qualifies
    s = {"notify_min_severity": "warning", "monitor_ping": False, "monitor_ports": True}
    assert not event_qualifies({"category": "internet_ping_timeout", "severity": "critical"}, s)
    assert event_qualifies({"category": "port_speed", "severity": "warning"}, s)
    assert not event_qualifies({"category": "port_speed", "severity": "warning"}, dict(s, monitor_ports=False))
