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
