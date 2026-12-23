"""Tests für Paket P3: Diagnose-Regeln, Störungsfälle, Marker, Latenz-Verteilung, Muster."""
import time

import pytest

GW, SW, AP = "aa:00:00:00:00:01", "aa:00:00:00:00:02", "aa:00:00:00:00:03"


@pytest.fixture()
def diag(nc_db):
    from nc.diagnosis import engine
    engine.reset()
    yield engine
    engine.reset()


def measure(name, floor="EG", loss_gw=0.0, loss_inet=0.0, lat_gw=2.0, lat_inet=15.0, jitter=1.0,
            conn="wlan", rssi=-55, band="5", ts=None, mac=None, ap=None, switch=None, port=None):
    from nc.db import repo_clients, repo_measurements
    ts = ts or time.time()
    for label, ip, loss, lat in (("Gateway", "192.168.1.1", loss_gw, lat_gw),
                                 ("Internet", "1.1.1.1", loss_inet, lat_inet)):
        received = round(10 * (1 - loss / 100))
        repo_measurements.insert(ts, name, floor, label, ip, 10, received, loss, lat if received else None,
                                 jitter, conn, None, 36, rssi, band, None, None)
    if mac:
        repo_clients.upsert(mac, ts, name=name, is_wired=conn == "lan", ap_mac=ap, switch_mac=switch,
                            switch_port=port)


def network():
    from nc.db import repo_topology, repo_unifi
    now = time.time()
    repo_unifi.upsert_device(now, GW, "UDM Pro", "udm", 1, {})
    repo_unifi.upsert_device(now, SW, "Switch EG", "usw", 1, {})
    repo_unifi.upsert_device(now, AP, "AP 1.OG", "uap", 1, {})
    repo_unifi.set_floor(SW, "EG", "manual")
    repo_unifi.set_floor(AP, "1.OG", "manual")
    repo_topology.upsert(SW, GW, 2)
    repo_topology.upsert(AP, SW, 5)


def top_finding():
    from nc.diagnosis.rules import evaluate
    from nc.diagnosis.snapshot import build
    findings = evaluate(build())
    return findings[0] if findings else None, findings


# --------------------------------------------------------------------------- Regeln

def test_no_data_is_unknown(diag):
    ov = diag.overview()
    assert ov["diagnosis"]["level"] == "unknown"
    assert [a["area"] for a in ov["areas"]] == ["agents", "lan", "wlan", "gateway", "internet"]


def test_all_fine(diag):
    measure("PC-A", mac="11:00:00:00:00:01")
    ov = diag.overview()
    assert ov["diagnosis"]["level"] == "ok"
    assert ov["diagnosis"]["text"] == "Gerade alles in Ordnung"
    assert ov["floors"][0]["floor"] == "EG" and ov["floors"][0]["level"] == "ok"


def test_uplink_saturated_with_affected_agents(diag):
    from nc.db import repo_lan_throughput
    network()
    measure("PC-A", loss_gw=5, loss_inet=6, mac="11:00:00:00:00:01", ap=AP)
    measure("TV-Box", loss_gw=3, loss_inet=4, mac="11:00:00:00:00:02", ap=AP)
    repo_lan_throughput.insert([{"device_mac": AP, "port_idx": None, "rx_bps": 950e6, "tx_bps": 20e6,
                                 "link_mbps": 1000}])
    f, findings = top_finding()
    assert f.cause_rule == "uplink_saturated"
    assert f.title.startswith("Uplink von AP 1.OG zu 95 %")
    assert set(f.agents) == {"PC-A", "TV-Box"}
    assert f.confidence >= 0.6
    text = diag.overview()["diagnosis"]["text"]
    assert text.startswith("Wahrscheinlich: Uplink von AP 1.OG")


def test_uplink_saturated_without_victims_is_no_cause(diag):
    from nc.db import repo_lan_throughput
    network()
    measure("PC-A", mac="11:00:00:00:00:01", ap=AP)
    repo_lan_throughput.insert([{"device_mac": AP, "port_idx": None, "rx_bps": 950e6, "tx_bps": 0,
                                 "link_mbps": 1000}])
    f, _ = top_finding()
    assert f is None
    ov = diag.overview()
    lan = next(a for a in ov["areas"] if a["area"] == "lan")
    assert lan["level"] == "critical" and "Uplink" in lan["reason"]


def test_wan_outside(diag):
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    f, _ = top_finding()
    assert f.cause_rule == "wan_outside"
    assert f.area == "internet"
    assert f.confidence >= 0.5


def test_wifi_congestion_on_ap(diag):
    from nc.core.events import emit
    network()
    measure("PC-A", floor="1.OG", loss_inet=5, loss_gw=5, mac="11:00:00:00:00:01", ap=AP)
    measure("PC-B", floor="EG", conn="lan", rssi=None, mac="11:00:00:00:00:02", switch=SW)
    emit("unifi", "critical", "wifi_congestion", "WLAN-Funk wifi1 an 'AP 1.OG': Kanalauslastung 88%",
         device_name="AP 1.OG", floor="1.OG", detail={"radio": "na", "cu_total": 88})
    f, _ = top_finding()
    assert f.cause_rule == "wifi_congestion_ap"
    assert "88 %" in f.title and "5 GHz" in f.title
    assert f.agents == ["PC-A"]


def test_weak_signal_single_device(diag):
    measure("Notebook", loss_gw=4, loss_inet=4, rssi=-82)
    measure("PC-B", floor="1.OG")
    f, findings = top_finding()
    assert f.cause_rule == "weak_signal"
    assert "-82 dBm" in f.title
    # single_device ist durch weak_signal schon erklärt
    assert not any(x.cause_rule == "single_device" for x in findings)


def test_common_floor(diag):
    measure("PC-A", floor="1.OG", loss_gw=5, loss_inet=5)
    measure("PC-B", floor="1.OG", loss_gw=6, loss_inet=6)
    measure("PC-C", floor="EG")
    f, _ = top_finding()
    assert f.cause_rule == "common_segment"
    assert "1.OG" in f.title


def test_common_segment_by_topology(diag):
    network()
    measure("PC-A", loss_gw=5, loss_inet=5, mac="11:00:00:00:00:01", ap=AP, floor="1.OG")
    measure("PC-B", loss_gw=5, loss_inet=5, mac="11:00:00:00:00:02", ap=AP, floor="2.OG")
    measure("PC-C", conn="lan", rssi=None, mac="11:00:00:00:00:03", switch=SW)
    f, _ = top_finding()
    assert f.cause_rule == "common_segment"
    assert f.key == f"common_segment:{AP}"


def test_device_offline(diag):
    from nc.db import repo_unifi
    network()
    repo_unifi.upsert_device(time.time(), AP, "AP 1.OG", "uap", 0, {})
    measure("PC-A", loss_gw=100, loss_inet=100, mac="11:00:00:00:00:01", ap=AP)
    f, _ = top_finding()
    assert f.cause_rule == "device_offline"
    assert f.level == "critical" and f.confidence >= 0.8


def test_broken_rule_does_not_stop_others(diag, monkeypatch):
    from nc.diagnosis import rules

    def boom(snap):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(rules, "RULES", [boom, rules.rule_wan_outside])
    measure("PC-A", loss_inet=20)
    f, _ = top_finding()
    assert f.cause_rule == "wan_outside"


# --------------------------------------------------------------------------- Störungsfälle

def test_cycle_opens_updates_and_closes_incident(diag):
    from nc.db import repo_agent_commands, repo_events, repo_incidents
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    r1 = diag.run_cycle()
    assert len(r1["opened"]) == 1
    inc = repo_incidents.get(r1["opened"][0])
    assert inc["cause_rule"] == "wan_outside" and inc["status"] == "open"
    diag_events = repo_events.search(0, category=["diagnosis"])
    assert diag_events and diag_events[0]["detail"]["incident_id"] == inc["id"]
    cmds = repo_agent_commands.recent()
    assert {c["device_name"] for c in cmds} == {"PC-A", "PC-B"}
    assert all(c["kind"] == "traceroute" and c["payload"] == {"target": "1.1.1.1", "trigger": "anomaly"}
               for c in cmds)

    r2 = diag.run_cycle()
    assert r2["opened"] == [] and r2["updated"] == [inc["id"]]
    assert len(repo_agent_commands.recent()) == 2       # keine zweite Traceroute (Cooldown)

    # Später: Messwerte veraltet, Befund weg -> nach CLOSE_AFTER_SECONDS schließen
    later = time.time() + diag.CLOSE_AFTER_SECONDS + 120
    r3 = diag.run_cycle(now=later)
    assert r3["closed"] == [inc["id"]]
    assert repo_incidents.get(inc["id"])["status"] == "closed"


def test_new_events_are_grouped_into_incident(diag):
    from nc.core.events import emit
    from nc.db import repo_incidents
    measure("PC-A", floor="1.OG", loss_gw=5, loss_inet=5)
    measure("PC-B", floor="1.OG", loss_gw=6, loss_inet=6)
    measure("PC-C", floor="EG")
    inc_id = diag.run_cycle()["opened"][0]
    ev = emit("agent", "warning", "jitter", "Jitter 50 ms", device_name="PC-B", floor="1.OG")
    diag.run_cycle()
    assert ev in repo_incidents.event_ids(inc_id)


def test_auto_traceroute_can_be_disabled(diag):
    from nc.db import repo_agent_commands
    from nc.settings import store
    store.update({"traceroute_auto": False})
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    diag.run_cycle()
    assert repo_agent_commands.recent() == []


# --------------------------------------------------------------------------- API

def test_api_overview_and_incidents(clients, diag):
    remote, _ = clients
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    diag.run_cycle()
    ov = remote.get("/api/v2/overview").json()
    assert ov["diagnosis"]["cause_rule"] == "wan_outside"
    assert ov["diagnosis"]["incident_id"] == ov["open_incidents"][0]["id"]
    lst = remote.get("/api/v2/incidents?range=1h&status=open").json()
    assert lst["total"] == 1
    inc_id = lst["items"][0]["id"]
    detail = remote.get(f"/api/v2/incidents/{inc_id}").json()
    assert detail["diagnosis"]["cause_rule"] == "wan_outside"
    assert any(e["category"] == "diagnosis" for e in detail["events"])
    assert remote.get("/api/v2/incidents/9999").status_code == 404
    assert remote.get("/api/v2/incidents?status=foo").status_code == 422
    assert remote.get("/api/v2/incidents?range=2h").status_code == 422


def test_api_mark_creates_commands_and_incident(clients, diag):
    remote, _ = clients
    from nc.db import repo_agent_commands, repo_events
    measure("PC-A")
    measure("PC-B", floor="1.OG")
    res = remote.post("/api/v2/mark", json={"note": "Videocall hängt", "device_name": "PC-A"}).json()
    assert res["status"] == "ok" and res["incident_id"]
    cmds = {c["id"]: c for c in repo_agent_commands.recent()}
    assert sorted(res["commands"]) == sorted(cmds)
    kinds = sorted((c["kind"], c["device_name"]) for c in cmds.values())
    assert kinds == [("measure_now", "PC-A"), ("traceroute", "PC-A")]
    trace = next(c for c in cmds.values() if c["kind"] == "traceroute")
    assert trace["payload"] == {"target": "1.1.1.1", "trigger": "mark"}
    marker = repo_events.get(res["event_id"])
    assert marker["category"] == "user_marker" and "PC-A" in marker["detail"]["agents"]

    # Traceroute-Ergebnis des Agenten landet im Störungsfall
    r = remote.post("/api/v2/traceroute", json={
        "device_name": "PC-A", "target": "1.1.1.1", "trigger": "command", "command_id": trace["id"],
        "hops": [{"hop": 1, "ip": "192.168.1.1", "rtt_ms": [1.0]}, {"hop": 2, "ip": "1.1.1.1", "rtt_ms": [14.0]}]})
    assert r.status_code == 200
    diag.run_cycle()
    detail = remote.get(f"/api/v2/incidents/{res['incident_id']}").json()
    assert detail["title"].startswith("Ruckler gemeldet an PC-A")
    assert [t["device_name"] for t in detail["traceroutes"]] == ["PC-A"]
    assert any(e["category"] == "traceroute" for e in detail["events"])


def test_api_mark_without_body_targets_all_agents(clients, diag):
    remote, _ = clients
    measure("PC-A")
    measure("PC-B", floor="1.OG")
    res = remote.post("/api/v2/mark").json()
    assert len(res["commands"]) == 4


def test_mark_joins_existing_incident(diag):
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    inc_id = diag.run_cycle()["opened"][0]
    res = diag.mark("ruckelt", "PC-A")
    assert res["incident_id"] == inc_id


# --------------------------------------------------------------------------- Latenz-Verteilung

def test_percentiles():
    from nc.diagnosis.latency import histogram, percentile
    vals = sorted(float(x) for x in range(1, 101))
    assert percentile(vals, 50) == 50.5
    assert percentile(vals, 95) == 95.0
    assert percentile(vals, 99) == 99.0
    assert percentile([], 50) is None
    h = histogram([1, 3, 7, 30, 120])
    assert sum(b["count"] for b in h) == 5
    assert h[-1]["le_ms"] == 200


def test_api_latency_distribution(clients):
    remote, _ = clients
    now = time.time()
    for i in range(20):
        measure("PC-A", lat_inet=10 + i, lat_gw=2, ts=now - 600 + i * 10, loss_inet=10 if i == 0 else 0)
    d = remote.get("/api/v2/latency/distribution?device=PC-A&target=Internet&range=1h").json()
    assert d["count"] == 20 and d["p50_ms"] == 19.5 and d["max_ms"] == 29.0
    assert d["loss_percent"] == 0.5
    assert remote.get("/api/v2/latency/distribution?device=PC-A&range=1h").json()["count"] == 40
    assert remote.get("/api/v2/latency/distribution?device=Fremd").json()["count"] == 0
    assert remote.get("/api/v2/latency/distribution").status_code == 422


# --------------------------------------------------------------------------- Muster

def _evening_events(days, hours=(19, 20, 21), floor="1.OG", radio="ng"):
    from nc.db import repo_events
    lt = time.localtime()
    base = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    for d in range(1, days + 1):
        for h in hours:
            repo_events.insert(base - d * 86400 + h * 3600 + 600, "unifi", "warning", "wifi_congestion",
                               "AP 1.OG", floor, "Kanalauslastung 80%", {"radio": radio, "cu_total": 80})


def test_patterns_every_evening(clients):
    remote, _ = clients
    _evening_events(6)
    res = remote.get("/api/v2/patterns?range=7d").json()
    assert res["heatmap"]["total"] == 18
    p = res["patterns"][0]
    assert p["hour_from"] == 19 and p["hour_to"] == 22
    assert p["floor"] == "1.OG" and p["band"] == "2.4"
    assert p["text"] == "jeden Abend 19–22 Uhr, 2,4 GHz, 1.OG"
    assert p["occurrences"] == 6
    # das allgemeine Muster ohne Etage/Band ist durch das spezifische erklärt
    assert not any(x["floor"] is None and x["band"] is None and x["hour_from"] == 19 for x in res["patterns"])


def test_patterns_need_enough_days(clients):
    remote, _ = clients
    _evening_events(2)
    assert remote.get("/api/v2/patterns?range=7d").json()["patterns"] == []
    assert remote.get("/api/v2/patterns?range=1h").json()["patterns"] == []
    assert remote.get("/api/v2/patterns?range=3d").status_code == 422


def test_weekday_text():
    from nc.diagnosis.patterns import _weekday_text
    assert _weekday_text({0, 1, 2, 3}, 8) == "werktags morgens"
    assert _weekday_text({5, 6}, 15) == "am Wochenende nachmittags"
    assert _weekday_text({0, 2}, 2) == "Mo, Mi nachts"


# --------------------------------------------------------------------------- P10-A2

def test_api_mark_unknown_device_gets_own_and_active_commands(clients, diag):
    """Unbekannter device_name (z. B. neuer Agent): eigene Aufträge plus die aktiven Agenten."""
    remote, _ = clients
    from nc.db import repo_agent_commands
    measure("PC-A")
    res = remote.post("/api/v2/mark", json={"device_name": "Neu-PC"}).json()
    cmds = {c["id"]: c for c in repo_agent_commands.recent()}
    assert sorted(res["commands"]) == sorted(cmds)
    assert sorted((c["kind"], c["device_name"]) for c in cmds.values()) == [
        ("measure_now", "Neu-PC"), ("measure_now", "PC-A"), ("traceroute", "Neu-PC"), ("traceroute", "PC-A")]
    assert all(c["payload"] == {"trigger": "mark"} for c in cmds.values() if c["kind"] == "measure_now")
    assert all(c["payload"]["trigger"] == "mark" and c["payload"]["target"]
               for c in cmds.values() if c["kind"] == "traceroute")


def test_incident_level(clients, diag):
    remote, _ = clients
    from nc.core.events import emit
    from nc.db import repo_incidents
    lvl = diag.incident_level
    assert lvl({"status": "closed", "scope": {"level": "critical"}, "confidence": 0.9}) == "ok"
    assert lvl({"status": "open", "scope": {}, "confidence": None}) == "warning"
    assert lvl({"status": "open", "scope": {"level": "critical"}, "confidence": 0.8}) == "critical"
    assert lvl({"status": "open", "scope": {"level": "critical"}, "confidence": 0.45}) == "warning"
    assert lvl({"status": "open", "scope": {"level": "warning"}, "confidence": None}, True) == "critical"

    warn = repo_incidents.open_incident("WLAN wackelt", "wifi", 0.7, {"level": "warning"})
    crit = repo_incidents.open_incident("Marker", "user_marker", None, {"level": "warning"})
    repo_incidents.attach_events(crit, [emit("agent", "critical", "disconnect", "weg", device_name="PC-A")])
    done = repo_incidents.open_incident("Alt", "wan_outside", 0.9, {"level": "critical"})
    repo_incidents.close(done)
    items = {i["id"]: i["level"] for i in remote.get("/api/v2/incidents").json()["items"]}
    assert items == {warn: "warning", crit: "critical", done: "ok"}
    assert remote.get(f"/api/v2/incidents/{crit}").json()["level"] == "critical"
    ov = {i["id"]: i["level"] for i in remote.get("/api/v2/overview").json()["open_incidents"]}
    assert ov == {warn: "warning", crit: "critical"}


def test_diagnosis_settings_replace_constants(diag):
    from nc.db import repo_incidents
    from nc.settings import store
    measure("PC-A", loss_inet=20)
    measure("PC-B", loss_inet=15, floor="1.OG")
    store.update({"diagnosis_min_confidence": 1.0})       # nichts ist so sicher -> kein Fall
    assert diag.run_cycle()["opened"] == []
    store.update({"diagnosis_min_confidence": 0.4, "incident_close_after_seconds": 3600})
    inc_id = diag.run_cycle()["opened"][0]
    later = time.time() + diag.CLOSE_AFTER_SECONDS + 120  # alter Festwert reicht nicht mehr
    assert diag.run_cycle(now=later)["closed"] == []
    assert diag.run_cycle(now=time.time() + 3600 + 120)["closed"] == [inc_id]
    assert repo_incidents.get(inc_id)["status"] == "closed"
