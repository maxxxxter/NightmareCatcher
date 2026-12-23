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


def test_meta_categories_lists_new_categories(clients):
    remote, _ = clients
    cats = remote.get("/api/v2/meta/categories").json()["categories"]
    assert cats["internet_ping_timeout"] == {"label": "Internet-Ping: Ausfall", "area": "internet",
                                             "toggle": "monitor_ping"}
    assert cats["internet_ping_latency"] == {"label": "Internet-Ping: Latenz", "area": "internet",
                                             "toggle": "monitor_ping"}
    assert cats["port_speed"] == {"label": "Link-Geschwindigkeit gefallen", "area": "lan", "toggle": "monitor_ports"}
    assert cats["ping_timeout"]["area"] == "lan"


def test_new_categories_filterable_in_events_api(clients):
    from nc.core.events import emit
    remote, _ = clients
    emit("server", "critical", "internet_ping_timeout", "Dauerping zu Internet (1.1.1.1): keine Antwort")
    emit("unifi", "warning", "port_speed", "Port 5 an 'Switch EG': Link-Geschwindigkeit gefallen")
    emit("server", "critical", "ping_timeout", "Dauerping zu Gateway (192.168.1.1): keine Antwort")
    got = remote.get("/api/v2/events", params={"category": "internet_ping_timeout,port_speed"}).json()
    assert sorted(e["category"] for e in got) == ["internet_ping_timeout", "port_speed"]
