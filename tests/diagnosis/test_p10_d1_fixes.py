"""Paket p10-d1: verifizierte Funde in Diagnose, Benachrichtigung und Heimnetz-Ampel."""
import time

import pytest

from tests.diagnosis.test_diagnosis import measure


@pytest.fixture()
def diag(nc_db):
    from nc.diagnosis import engine
    engine.reset()
    yield engine
    engine.reset()


def _area(ov, key):
    return next(a for a in ov["areas"] if a["area"] == key)


# --------------------------------------------------------------------------- 1. Internet-Ampel

def test_wan_recovery_event_clears_earlier_outage(diag):
    from nc.bridge import webhook
    now = time.time()
    measure("PC-A")
    webhook.handle({"title": "WAN1 ausgefallen", "wan": "WAN1", "level": "critical"}, ts=now - 120)
    ov = diag.overview()
    assert _area(ov, "internet")["level"] == "critical"
    webhook.handle({"title": "WAN1 wieder online", "wan": "WAN1", "level": "info"}, ts=now - 30)
    ov = diag.overview()
    assert _area(ov, "internet")["level"] != "critical", _area(ov, "internet")


def test_wan_recovery_of_other_wan_keeps_outage(diag):
    from nc.bridge import webhook
    now = time.time()
    measure("PC-A")
    webhook.handle({"title": "WAN1 ausgefallen", "wan": "WAN1", "level": "critical"}, ts=now - 120)
    webhook.handle({"title": "WAN2 wieder online", "wan": "WAN2", "level": "info"}, ts=now - 30)
    from nc.db import repo_wan_context
    repo_wan_context.insert("webhook", ts=now - 130, up=False)      # Kontext älter, ohne Aussage zu WAN1
    ov = diag.overview()
    assert _area(ov, "internet")["level"] == "critical"


def test_gateway_wan_status_cleared_by_later_context_up(diag):
    from nc.core.events import emit
    from nc.db import repo_wan_context
    now = time.time()
    measure("PC-A")
    emit("unifi", "critical", "wan_status", "WAN-Subsystem meldet Status 'error'", device_name="Gateway",
         ts=now - 100)
    assert _area(diag.overview(), "internet")["level"] == "critical"
    repo_wan_context.insert("unifi_gateway", ts=now - 20, up=True)
    assert _area(diag.overview(), "internet")["level"] != "critical"


# --------------------------------------------------------------------------- 3. Doppelte Traceroute

def test_mark_reuses_open_traceroute(diag):
    from nc.db import repo_agent_commands
    measure("PC-A")
    first = diag.mark("ruckelt", "PC-A")
    second = diag.mark("immer noch", "PC-A")
    traces = [c for c in repo_agent_commands.recent() if c["kind"] == "traceroute"]
    assert len(traces) == 1
    assert traces[0]["id"] in first["commands"] and traces[0]["id"] in second["commands"]
    # erledigt -> der nächste Marker darf wieder eine eigene Traceroute anstoßen
    repo_agent_commands.complete(traces[0]["id"], "PC-A", {"ok": True})
    third = diag.mark("schon wieder", "PC-A")
    traces = [c for c in repo_agent_commands.recent() if c["kind"] == "traceroute"]
    assert len(traces) == 2 and traces[0]["id"] in third["commands"]


def test_mark_after_auto_trace_does_not_double(diag):
    from nc.db import repo_agent_commands
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    diag.run_cycle()                                    # Fall auf -> automatische Traceroute
    before = [c for c in repo_agent_commands.recent() if c["kind"] == "traceroute" and c["device_name"] == "PC-A"]
    assert len(before) == 1
    res = diag.mark("ruckelt", "PC-A")
    after = [c for c in repo_agent_commands.recent() if c["kind"] == "traceroute" and c["device_name"] == "PC-A"]
    assert len(after) == 1 and after[0]["id"] in res["commands"]


# --------------------------------------------------------------------------- 2. Marker-Kontext

def test_mark_attaches_only_related_events(diag):
    from nc.core.events import emit
    from nc.db import repo_incidents, repo_topology, repo_unifi
    from tests.diagnosis.test_diagnosis import AP, GW, SW
    now = time.time()
    repo_unifi.upsert_device(now, GW, "UDM Pro", "udm", 1, {})
    repo_unifi.upsert_device(now, SW, "Switch EG", "usw", 1, {})
    repo_unifi.upsert_device(now, AP, "AP EG", "uap", 1, {})
    repo_topology.upsert(SW, GW, 2)
    repo_topology.upsert(AP, SW, 5)
    measure("PC-A", floor="EG", mac="11:00:00:00:00:01", ap=AP)
    measure("PC-B", floor="1.OG", mac="11:00:00:00:00:02")
    own = emit("agent", "warning", "jitter", "PC-A: Jitter 40 ms", device_name="PC-A", floor="EG", ts=now - 5)
    path = emit("unifi", "warning", "port_errors", "Port 5 an 'Switch EG': +3 Fehler", device_name="Switch EG",
                ts=now - 4)
    foreign = emit("agent", "warning", "packet_loss", "PC-B: Verlust 5 %", device_name="PC-B", floor="1.OG",
                   ts=now - 3)
    res = diag.mark("ruckelt", "PC-A", now=now)
    ids = set(repo_incidents.event_ids(res["incident_id"]))
    assert own in ids and path in ids
    assert foreign not in ids
    assert res["context_count"] == 2


# --------------------------------------------------------------------------- 4. rule_wan_outside

def _server_pings(inet, gw=None, now=None):
    """inet/gw: Liste von RTTs (None = Timeout), jüngster zuletzt, im Abstand von 2 s."""
    from nc.core import state
    now = now or time.time()
    for label, rtts in (("Internet", inet), ("Gateway", gw if gw is not None else [1.0] * len(inet))):
        for i, rtt in enumerate(rtts):
            state.ping_buffer(label).append({"ts": now - 2 * (len(rtts) - i), "rtt": rtt})


def test_single_lost_server_ping_opens_no_incident(diag):
    from nc.diagnosis.snapshot import build
    rtts = [15.0] * 60
    rtts[30] = None
    _server_pings(rtts)
    snap = build()
    assert snap.server_pings["Internet"]["level"] == "ok"
    assert diag.run_cycle()["opened"] == []


def test_three_lost_server_pings_count(diag):
    from nc.diagnosis.snapshot import build
    rtts = [15.0] * 60
    for i in (5, 20, 40):
        rtts[i] = None
    _server_pings(rtts)
    assert build().server_pings["Internet"]["level"] == "warning"


def test_server_ping_alone_is_not_a_confident_wan_case(diag):
    from nc.diagnosis.rules import evaluate
    from nc.diagnosis.snapshot import build
    rtts = [15.0] * 50 + [None, 15.0, None, 15.0, None, 15.0] + [15.0] * 4
    _server_pings(rtts)
    f = next(x for x in evaluate(build()) if x.cause_rule == "wan_outside")
    assert f.confidence < 0.4
    assert diag.run_cycle()["opened"] == []


def test_wan_outside_title_does_not_claim_home_ok_when_home_is_bad(diag):
    from nc.core import state
    from nc.diagnosis.rules import evaluate
    from nc.diagnosis.snapshot import build
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    f = next(x for x in evaluate(build()) if x.cause_rule == "wan_outside")
    assert f.title == "Internetleitung (draußen), Heimnetz unauffällig"
    # Router überlastet -> Heimnetz ist nicht unauffällig
    state.gateway_health.update({"cpu": 99, "levels": {"cpu": "critical"}})
    findings = evaluate(build())
    f = next(x for x in findings if x.cause_rule == "wan_outside")
    assert "Heimnetz unauffällig" not in f.title
    assert any("Heimnetz ebenfalls auffällig" in e.text for e in f.evidence)


# --------------------------------------------------------------------------- 5. Server-Dauerping

def test_server_ping_critical_only_after_three_timeouts_in_row(nc_db):
    from nc.collectors import ping
    from nc.db import repo_events
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    targets = ping.check_targets(s)[:1]                 # Gateway
    sev = lambda: [e["severity"] for e in repo_events.since(0) if e["category"] == "ping_timeout"]  # noqa: E731
    ping.record(targets, [None], s, 1000.0)
    assert sev() == []
    ping.record(targets, [2.0], s, 1002.0)
    ping.record(targets, [None], s, 1004.0)
    assert sev() == []                                  # unterbrochen: wieder nur einer in Folge
    ping.record(targets, [None], s, 1006.0)
    assert sev() == ["warning"]
    ping.record(targets, [None], s, 1008.0)
    assert sorted(sev()) == ["critical", "warning"]


# --------------------------------------------------------------------------- 6. home-health

def test_home_health_ignores_wan_side_effects(nc_db):
    from nc.bridge import home_health
    from nc.core import state
    from nc.core.events import emit
    from nc.db import repo_incidents
    state.gateway_health.update({"cpu": 10, "levels": {"cpu": "ok"}})
    emit("agent", "critical", "packet_loss", "Auffällig zu Internet (1.1.1.1): 100% Verlust, keine Antwort",
         device_name="PC-A", detail={"target_label": "Internet", "target_ip": "1.1.1.1", "loss_percent": 100})
    emit("agent", "warning", "packet_loss", "Auffällig zu Google (8.8.8.8): 20% Verlust",
         device_name="PC-A", detail={"target_label": "Google", "target_ip": "8.8.8.8", "loss_percent": 20})
    inc = repo_incidents.open_incident("Internetleitung (draußen)", "wan_outside", 0.8,
                                       {"area": "internet", "outside": True, "level": "critical"})
    emit("diagnosis", "critical", "diagnosis", "Störung erkannt: Internetleitung (draußen)",
         detail={"incident_id": inc})
    emit("system", "warning", "notify_failed", "Benachrichtigung über ntfy fehlgeschlagen")
    d = home_health.compute()
    assert d["level"] == "ok", d
    # Gateway-Ziel des Agenten bleibt drinnen
    emit("agent", "warning", "packet_loss", "Auffällig zu Gateway (192.168.1.1): 20% Verlust",
         device_name="PC-A", detail={"target_label": "Gateway", "target_ip": "192.168.1.1", "loss_percent": 20})
    assert home_health.compute()["level"] == "warning"


def test_home_health_incident_level_matches_overview(nc_db):
    from nc.bridge import home_health
    from nc.core.events import emit
    from nc.db import repo_incidents
    from nc.diagnosis import engine
    inc = repo_incidents.open_incident("Switch EG wackelt", "port_errors", 0.5, {"level": "critical", "area": "lan"})
    emit("diagnosis", "critical", "diagnosis", "Störung erkannt: Switch EG wackelt (Sicherheit 50 %)",
         detail={"incident_id": inc})
    summary = engine.incident_summaries(repo_incidents.list_open())[0]
    d = home_health.compute()
    assert summary["level"] == "warning" and d["level"] == "warning"
    # sicherer Befund -> beide critical
    repo_incidents.update(inc, confidence=0.8)
    summary = engine.incident_summaries(repo_incidents.list_open())[0]
    assert summary["level"] == "critical" and home_health.compute()["level"] == "critical"


# --------------------------------------------------------------------------- 11. Muster über Mitternacht

def test_pattern_across_midnight_is_one_window(clients):
    from tests.diagnosis.test_diagnosis import _evening_events
    remote, _ = clients
    _evening_events(6, hours=(22, 23, 24, 25))          # 22–2 Uhr (24/25 = 0/1 Uhr am Folgetag)
    res = remote.get("/api/v2/patterns?range=7d").json()
    p = res["patterns"][0]
    assert (p["hour_from"], p["hour_to"]) == (22, 2), res["patterns"]
    assert p["text"] == "jede Nacht 22–2 Uhr, 2,4 GHz, 1.OG"
    assert p["occurrences"] == 6
    assert not any(x["hour_from"] == 0 for x in res["patterns"])
