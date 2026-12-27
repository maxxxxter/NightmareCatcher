"""Diagnose-Engine: Befunde -> Diagnose-Satz, Störungsfälle (Incidents), Marker.

Ablauf einer Runde (Loop "diagnosis", alle CYCLE_SECONDS):
1. Snapshot bauen, alle Regeln anwenden (rules.evaluate).
2. Jeder belastbare Befund (Konfidenz >= diagnosis_min_confidence) gehört zu genau
   einem offenen Störungsfall (Schlüssel = Ort der Ursache). Neu -> Fall öffnen,
   Ereignis "diagnosis" erzeugen, bei Bedarf Traceroute bei den betroffenen
   Agenten anstoßen. Bekannt -> Fall aktualisieren.
3. Neue Ereignisse seit der letzten Runde werden passenden offenen Fällen
   zugeordnet (gleiches Gerät, gleiche Etage, Internet-Fall).
4. Fälle, deren Befund seit incident_close_after_seconds nicht mehr auftaucht, werden geschlossen.

Die beiden Grenzen sind Einstellungen (Gruppe general, erweitert); die Konstanten
INCIDENT_MIN_CONFIDENCE und CLOSE_AFTER_SECONDS sind nur noch der Ersatzwert.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Optional

from nc.core import events as core_events
from nc.core.events import emit
from nc.core.registry import register_loop
from nc.db import repo_agent_commands, repo_events, repo_incidents, repo_traceroutes
from nc.db.conn import query
from nc.diagnosis import health
from nc.diagnosis.rules import Finding, evaluate
from nc.diagnosis.snapshot import Snapshot, build

log = logging.getLogger("nc.diagnosis")

CYCLE_SECONDS = 30
INCIDENT_MIN_CONFIDENCE = 0.4      # ab hier wird ein Störungsfall geöffnet (Ersatz für diagnosis_min_confidence)
LIKELY_CONFIDENCE = 0.6            # ab hier "Wahrscheinlich", darunter "Möglicherweise"
CLOSE_AFTER_SECONDS = 600          # Fall schließen, wenn der Befund so lange fehlt (Ersatz, siehe unten)
MARKER_HOLD_SECONDS = 900          # Marker-Fälle ohne Befund bleiben so lange offen
TRACE_COOLDOWN_SECONDS = 900       # automatische Traceroute je Gerät höchstens so oft
MAX_TRACE_AGENTS = 3
MAX_MARK_AGENTS = 5
MAX_EVIDENCE = 8
GROUP_CATEGORIES_INFO = {"user_marker", "traceroute"}   # Info-Ereignisse, die trotzdem zugeordnet werden

_lock = threading.RLock()
_last_event_id: Optional[int] = None
# Für den Dispatcher (notify): Start der letzten abgeschlossenen Runde (snap.now) und die IDs der Fälle,
# die vor der ersten Runde nach dem Start schon offen waren (wann erfasst, welche IDs).
last_cycle_started_ts: float = 0.0
startup_open: Optional[tuple[float, frozenset[int]]] = None


def reset() -> None:
    """Für Tests."""
    global _last_event_id, last_cycle_started_ts, startup_open
    _last_event_id = None
    last_cycle_started_ts = 0.0
    startup_open = None


def startup_open_ids() -> Optional[tuple[float, frozenset[int]]]:
    """(Zeitpunkt, IDs) der beim Start offenen Fälle, sobald die erste Runde gelaufen ist, sonst None."""
    return startup_open


def min_confidence(s: dict) -> float:
    """Einstellung diagnosis_min_confidence (Ersatzwert INCIDENT_MIN_CONFIDENCE)."""
    try:
        return float(s.get("diagnosis_min_confidence") or INCIDENT_MIN_CONFIDENCE)
    except (TypeError, ValueError):
        return INCIDENT_MIN_CONFIDENCE


def close_after(s: dict) -> float:
    """Einstellung incident_close_after_seconds (Ersatzwert CLOSE_AFTER_SECONDS)."""
    try:
        return float(s.get("incident_close_after_seconds") or CLOSE_AFTER_SECONDS)
    except (TypeError, ValueError):
        return CLOSE_AFTER_SECONDS


# --------------------------------------------------------------------------- Diagnose-Satz

def _prefix(conf: float) -> str:
    return "Wahrscheinlich" if conf >= LIKELY_CONFIDENCE else "Möglicherweise"


def _open_by_key() -> dict[str, dict]:
    return {(i["scope"] or {}).get("key"): i for i in repo_incidents.list_open() if (i["scope"] or {}).get("key")}


def diagnosis_from(findings: list[Finding], snap: Snapshot, area_list: list[dict],
                   open_by_key: Optional[dict] = None) -> dict:
    open_by_key = open_by_key if open_by_key is not None else _open_by_key()
    min_conf = min_confidence(snap.settings)
    top = next((f for f in findings if f.confidence >= min_conf), None)
    if top:
        inc = open_by_key.get(top.key)
        evidence = [e.as_dict() for e in top.evidence[:MAX_EVIDENCE]]
        for other in findings[1:3]:
            if other.confidence >= min_conf and other.key != top.key:
                evidence.append({"kind": "rule", "text": f"Außerdem möglich: {other.title} "
                                 f"({other.confidence * 100:.0f} %)", "event_id": None, "ts": None,
                                 "value": other.confidence * 100, "unit": "%"})
        return {"level": top.level, "text": f"{_prefix(top.confidence)}: {top.title}", "cause_rule": top.cause_rule,
                "confidence": top.confidence, "since_ts": (inc or {}).get("opened_ts") or top.since_ts,
                "affected": top.affected, "evidence": evidence, "incident_id": (inc or {}).get("id")}
    bad = [a for a in area_list if a["level"] in ("warning", "critical")]
    if bad:
        bad.sort(key=lambda a: 0 if a["level"] == "critical" else 1)
        level = bad[0]["level"]
        text = f"Auffällig: {bad[0]['reason'] or bad[0]['label']}. Ursache noch unklar."
        ev = [{"kind": "rule", "text": f"{a['label']}: {a['reason']}", "event_id": None, "ts": None,
               "value": None, "unit": None} for a in bad[:4]]
        low = findings[0] if findings else None
        if low:
            ev.append({"kind": "rule", "text": f"Schwacher Verdacht: {low.title} ({low.confidence * 100:.0f} %)",
                       "event_id": None, "ts": None, "value": low.confidence * 100, "unit": "%"})
        return {"level": level, "text": text, "cause_rule": None, "confidence": None, "since_ts": None,
                "affected": [], "evidence": ev, "incident_id": None}
    if not snap.has_data():
        return {"level": "unknown", "text": "Noch keine Messdaten. Agent starten oder UniFi verbinden.",
                "cause_rule": None, "confidence": None, "since_ts": None, "affected": [], "evidence": [],
                "incident_id": None}
    return {"level": "ok", "text": "Gerade alles in Ordnung", "cause_rule": None, "confidence": None,
            "since_ts": None, "affected": [], "evidence": [], "incident_id": None}


def critical_incidents(ids: list[int]) -> set[int]:
    """IDs der Fälle, denen mindestens ein kritisches Ereignis zugeordnet ist (eine Abfrage)."""
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    rows = query(f"SELECT DISTINCT ie.incident_id FROM incident_events ie JOIN events e ON e.id = ie.event_id "
                 f"WHERE ie.incident_id IN ({marks}) AND e.severity = 'critical'", tuple(ids))
    return {r["incident_id"] for r in rows}


_critical_incidents = critical_incidents        # alter Name


def incident_level(inc: dict, has_critical_event: bool = False) -> str:
    """Ampel eines Störungsfalls: geschlossen -> ok. Offen -> Stufe des Befunds (scope.level bzw.
    scope.severity, sonst warning) oder critical, wenn ein kritisches Ereignis dazugehört.
    Ein kritischer Befund mit nur geringer Sicherheit ("Möglicherweise") bleibt warning."""
    if inc.get("status") != "open":
        return "ok"
    scope = inc.get("scope") or {}
    level = scope.get("level") or scope.get("severity")
    level = level if level in ("warning", "critical") else "warning"
    if has_critical_event:
        level = "critical"
    conf = inc.get("confidence")
    if level == "critical" and conf is not None and conf < LIKELY_CONFIDENCE:
        level = "warning"
    return level


def open_incident_levels(incidents: list[dict]) -> dict[int, str]:
    """Stufe je offenem Fall wie in der Übersicht (IncidentSummary.level), mit einer Abfrage.
    Gemeinsame Grundlage für Übersicht, Heimnetz-Ampel (home-health) und MQTT-Zustand."""
    crit = critical_incidents([i["id"] for i in incidents if i.get("status") == "open"])
    return {i["id"]: incident_level(i, i["id"] in crit) for i in incidents}


def is_outside_incident(inc: dict) -> bool:
    """Fall betrifft die Leitung nach draußen (Bereich internet bzw. scope.outside)."""
    scope = inc.get("scope") or {}
    return scope.get("area") in ("internet", "outside") or scope.get("outside") is True


def incident_summary(inc: dict, counts: Optional[dict] = None, critical: Optional[set] = None) -> dict:
    counts = counts if counts is not None else repo_incidents.event_counts([inc["id"]])
    critical = critical if critical is not None else _critical_incidents([inc["id"]])
    return {"id": inc["id"], "opened_ts": inc["opened_ts"], "closed_ts": inc["closed_ts"], "status": inc["status"],
            "title": inc["title"], "cause_rule": inc["cause_rule"], "confidence": inc["confidence"],
            "scope": inc["scope"] or {}, "event_count": counts.get(inc["id"], 0),
            "level": incident_level(inc, inc["id"] in critical)}


def incident_summaries(rows: list[dict]) -> list[dict]:
    """Mehrere Zusammenfassungen mit je einer Abfrage für Ereigniszahl und kritische Ereignisse."""
    ids = [r["id"] for r in rows]
    counts = repo_incidents.event_counts(ids)
    critical = _critical_incidents([r["id"] for r in rows if r["status"] == "open"])
    return [incident_summary(r, counts, critical) for r in rows]


def overview(now: Optional[float] = None) -> dict:
    snap = build(now)
    findings = evaluate(snap)
    area_list = health.areas(snap)
    open_incidents = repo_incidents.list_open()
    by_key = {(i["scope"] or {}).get("key"): i for i in open_incidents}
    return {"ts": snap.now, "diagnosis": diagnosis_from(findings, snap, area_list, by_key), "areas": area_list,
            "open_incidents": incident_summaries(open_incidents),
            "floors": health.floors(snap, findings)}


# --------------------------------------------------------------------------- Störungsfälle

def _scope_for(f: Finding, now: float, old: Optional[dict] = None) -> dict:
    scope = dict(old or {})
    scope.update({k: v for k, v in f.scope.items() if v not in (None, [], "")})
    devices = list(dict.fromkeys((old or {}).get("devices", []) + f.scope.get("devices", [])))
    scope.update({"key": f.key, "devices": devices, "affected": f.affected, "level": f.level,
                  "area": f.area, "last_seen_ts": now,
                  "evidence": [e.as_dict() for e in f.evidence[:MAX_EVIDENCE]]})
    return scope


def _first_floor(f: Finding) -> Optional[str]:
    floors = f.scope.get("floors") or ([f.scope["floor"]] if f.scope.get("floor") else [])
    return floors[0] if floors else None


def _trace_target(snap: Snapshot, agent_name: str) -> str:
    agent = snap.agents.get(agent_name)
    t = agent.worst_target() if agent else None
    if t and t.kind == "internet" and t.ip:
        return t.ip
    return snap.settings.get("ping_target_internet") or "1.1.1.1"


def _request_traces(snap: Snapshot, names: list[str], trigger: str, force: bool = False) -> list[int]:
    """Traceroute-Aufträge anlegen. Liegt für dasselbe Gerät und Ziel schon ein offener Auftrag
    (noch nicht erledigt, nicht verfallen), wird dessen ID zurückgegeben statt einen zweiten anzulegen,
    z. B. Marker kurz nach einer automatisch angestoßenen Traceroute."""
    ids = []
    for name in names:
        if not force and not core_events.should_fire(("diagnosis_trace", name), TRACE_COOLDOWN_SECONDS, snap.now):
            continue
        target = _trace_target(snap, name)
        existing = repo_agent_commands.find_open(name, "traceroute", target)
        ids.append(existing if existing is not None else
                   repo_agent_commands.create(name, "traceroute", {"target": target, "trigger": trigger}))
    return ids


def _upsert_incident(f: Finding, snap: Snapshot, open_by_key: dict) -> tuple[int, bool]:
    """Offenen Fall zum Befund holen oder anlegen. Gibt (id, neu) zurück."""
    inc = open_by_key.get(f.key)
    if inc:
        scope = _scope_for(f, snap.now, inc["scope"])
        repo_incidents.update(inc["id"], title=f.title, cause_rule=f.cause_rule, confidence=f.confidence,
                              scope=scope)
        inc["scope"] = scope
        if f.event_ids:
            repo_incidents.attach_events(inc["id"], f.event_ids)
        return inc["id"], False
    scope = _scope_for(f, snap.now)
    inc_id = repo_incidents.open_incident(f.title, f.cause_rule, f.confidence, scope,
                                          opened_ts=min(f.since_ts or snap.now, snap.now))
    open_by_key[f.key] = {"id": inc_id, "scope": scope, "opened_ts": f.since_ts or snap.now, "title": f.title}
    ev_id = emit("diagnosis", f.level if f.level in ("warning", "critical") else "warning", "diagnosis",
                 f"Störung erkannt: {f.title} (Sicherheit {f.confidence * 100:.0f} %)",
                 device_name=(f.affected or [None])[0], floor=_first_floor(f),
                 detail={"incident_id": inc_id, "cause_rule": f.cause_rule, "confidence": f.confidence,
                         "affected": f.affected}, ts=snap.now)
    repo_incidents.attach_events(inc_id, [x for x in [ev_id, *f.event_ids] if x])
    if snap.settings.get("traceroute_auto", True) and f.agents:
        _request_traces(snap, f.agents[:MAX_TRACE_AGENTS], "anomaly")
    return inc_id, True


def _matches(inc: dict, e: dict) -> bool:
    scope = inc["scope"] or {}
    if e["device_name"] and e["device_name"] in scope.get("devices", []):
        return True
    floors = scope.get("floors") or ([scope["floor"]] if scope.get("floor") else [])
    if e["floor"] and e["floor"] in floors and e["category"] not in GROUP_CATEGORIES_INFO:
        return True
    if scope.get("outside") and e["category"] in ("wan_latency", "wan_status", "bridge_alert"):
        return True
    return False


def _group_new_events(snap: Snapshot, open_incidents: list[dict]) -> None:
    global _last_event_id
    if _last_event_id is None:
        new = repo_events.since(snap.now - close_after(snap.settings), live_only=True)
    else:
        new = repo_events.after_id(_last_event_id, live_only=True)
    _last_event_id = max([_last_event_id or 0] + [e["id"] for e in new]) or repo_events.max_id()
    if not open_incidents:
        return
    for e in new:
        if e["category"] == "diagnosis":
            continue
        if e["severity"] == "info" and e["category"] not in GROUP_CATEGORIES_INFO:
            continue
        if repo_incidents.incident_for_event(e["id"]):
            continue
        for inc in sorted(open_incidents, key=lambda i: -(i.get("opened_ts") or 0)):
            if inc["opened_ts"] - 60 <= e["ts"] and _matches(inc, e):
                repo_incidents.attach_events(inc["id"], [e["id"]])
                break


def _close(inc: dict, now: float, reason: str) -> None:
    repo_incidents.close(inc["id"], now)
    ev_id = emit("diagnosis", "info", "diagnosis", f"Störung beendet: {inc['title']} ({reason})",
                 device_name=((inc["scope"] or {}).get("affected") or [None])[0],
                 detail={"incident_id": inc["id"], "closed": True}, ts=now)
    if ev_id:
        repo_incidents.attach_events(inc["id"], [ev_id])


def run_cycle(now: Optional[float] = None) -> dict:
    """Eine Diagnose-Runde. Gibt eine kleine Zusammenfassung zurück (für Tests und Log)."""
    global last_cycle_started_ts, startup_open
    with _lock:
        snap = build(now)
        findings = evaluate(snap)
        open_incidents = repo_incidents.list_open()
        if startup_open is None:
            startup_open = (time.time(), frozenset(i["id"] for i in open_incidents))
        open_by_key = {(i["scope"] or {}).get("key"): i for i in open_incidents if (i["scope"] or {}).get("key")}
        opened, updated, closed = [], [], []
        min_conf, close_s = min_confidence(snap.settings), close_after(snap.settings)
        for f in findings:
            if f.confidence < min_conf or f.level not in ("warning", "critical"):
                continue
            inc_id, new = _upsert_incident(f, snap, open_by_key)
            (opened if new else updated).append(inc_id)
        open_incidents = repo_incidents.list_open()
        _group_new_events(snap, open_incidents)
        seen = set(opened) | set(updated)
        for inc in open_incidents:
            if inc["id"] in seen:
                continue
            scope = inc["scope"] or {}
            last = scope.get("last_seen_ts") or inc["opened_ts"]
            hold = max(MARKER_HOLD_SECONDS, close_s) if scope.get("marker") else close_s
            if snap.now - last >= hold:
                _close(inc, snap.now, "seit einigen Minuten unauffällig")
                closed.append(inc["id"])
        last_cycle_started_ts = snap.now
        return {"findings": len(findings), "opened": opened, "updated": updated, "closed": closed}


@register_loop("diagnosis")
async def diagnosis_loop() -> None:
    await asyncio.sleep(5)          # erst Collectors und Agenten ankommen lassen
    while True:
        result = await asyncio.to_thread(run_cycle)
        if result["opened"] or result["closed"]:
            log.info("Diagnose: %s", result)
        await asyncio.sleep(CYCLE_SECONDS)


# --------------------------------------------------------------------------- Detail

def incident_detail(incident_id: int, now: Optional[float] = None) -> Optional[dict]:
    inc = repo_incidents.get(incident_id)
    if not inc:
        return None
    out = incident_summary(inc)
    scope = inc["scope"] or {}
    diag = None
    if inc["status"] == "open":
        snap = build(now)
        current = next((f for f in evaluate(snap) if f.key == scope.get("key")), None)
        if current:
            diag = diagnosis_from([current], snap, [], {scope.get("key"): inc})
    if diag is None:
        conf = inc["confidence"]
        prefix = _prefix(conf) + ": " if conf is not None else ""
        level = scope.get("level") or "warning"
        if inc["status"] == "closed":
            level = "ok"
        diag = {"level": level if level in ("ok", "warning", "critical", "unknown") else "warning",
                "text": prefix + inc["title"], "cause_rule": inc["cause_rule"], "confidence": conf,
                "since_ts": inc["opened_ts"], "affected": scope.get("affected", []),
                "evidence": scope.get("evidence", []), "incident_id": inc["id"]}
    events = repo_events.get_many(repo_incidents.event_ids(incident_id))
    trace_ids = {(e.get("detail") or {}).get("traceroute_id") for e in events if e["category"] == "traceroute"}
    until = inc["closed_ts"] or time.time()
    traces = {t["id"]: t for t in (repo_traceroutes.get(i) for i in trace_ids if i) if t}
    devices = set(scope.get("devices", []))
    for t in repo_traceroutes.between(inc["opened_ts"] - 60, until):
        if t["device_name"] in devices:
            traces.setdefault(t["id"], t)
    out.update({"diagnosis": diag, "events": events,
                "traceroutes": sorted(traces.values(), key=lambda t: t["ts"])})
    return out


# --------------------------------------------------------------------------- Marker

def _marker_context(context: list[dict], inc: dict, top: Optional[Finding], chain_names: list[str]) -> list[dict]:
    """Ereignisse aus dem Korrelationsfenster, die wirklich zum Marker gehören: zum Gerät, seiner
    Etage oder seinem Uplink-Pfad (über den Fall, dem der Marker zugeordnet ist, siehe _matches) bzw.
    zum Befund, der den Fall trägt. Fremde Ereignisse anderer Geräte/Etagen bleiben draußen."""
    top_ids = set(top.event_ids) if top else set()
    chain = set(chain_names)
    out = []
    for e in context:
        if e["severity"] == "info":
            continue
        if e["id"] in top_ids or (e["device_name"] and e["device_name"] in chain) or _matches(inc, e):
            out.append(e)
    return out


def mark(note: str = "", device_name: Optional[str] = None, now: Optional[float] = None) -> dict:
    """'Jetzt ruckelt es': Schnappschuss sichern, Störungsfall zuordnen, Traceroute/Messung anstoßen."""
    note = (note or "").strip()[:200]
    device_name = (device_name or "").strip()[:80] or None
    with _lock:
        snap = build(now)
        now = snap.now
        findings = evaluate(snap)
        area_list = health.areas(snap)
        diag = diagnosis_from(findings, snap, area_list)
        agent = snap.agents.get(device_name) if device_name else None
        snapshot = {
            "note": note, "device_name": device_name, "diagnosis": diag["text"], "level": diag["level"],
            "findings": [{"cause_rule": f.cause_rule, "title": f.title, "confidence": f.confidence,
                          "level": f.level} for f in findings[:5]],
            "areas": {a["area"]: a["level"] for a in area_list},
            "agents": {a.name: {"level": a.level, "problem": a.problem_text(), "rssi_dbm": a.rssi_dbm,
                                "band": a.band, "bssid": a.bssid,
                                "targets": [{"label": t.label, "loss_percent": t.loss_percent,
                                             "latency_ms": t.latency_ms, "jitter_ms": t.jitter_ms}
                                            for t in a.targets]}
                       for a in snap.active_agents()},
            "gateway": {k: snap.gateway.get(k) for k in ("cpu", "mem", "temp", "wan_latency_ms", "wan_status")
                        if k in snap.gateway},
            "uplinks": [{"device": snap.label_of(u["device_mac"]), "utilization_pct": u["utilization_pct"]}
                        for u in sorted(snap.uplinks, key=lambda u: -(u["utilization_pct"] or 0))[:4]],
            "server_pings": {k: {"rtt": v["rtt"], "loss_percent": v["loss_percent"]}
                             for k, v in snap.server_pings.items()},
        }
        where = f" an {device_name}" if device_name else ""
        msg = f"Ruckler gemeldet{where}" + (f": {note}" if note else "")
        event_id = emit("user", "info", "user_marker", msg, device_name=device_name or "Nutzer",
                        floor=agent.floor if agent else None, detail=snapshot, ts=now)
        # Uplink-Pfad des Geräts (AP/Switch bis zum Gateway), für die Zuordnung von Ereignissen
        chain_names = [snap.name_of(m) for m in (agent.chain if agent else [])]
        window = snap.settings.get("correlation_window_seconds") or 30
        context = [e for e in repo_events.since(now - window, now + window, live_only=True)
                   if e["category"] not in ("user_marker", "diagnosis")]

        open_by_key = _open_by_key()
        top = next((f for f in findings if f.confidence >= min_confidence(snap.settings)
                    and f.level in ("warning", "critical")), None)
        incident_id = None
        if top:
            incident_id, _ = _upsert_incident(top, snap, open_by_key)
        else:
            for inc in repo_incidents.list_open():
                if device_name and device_name in (inc["scope"] or {}).get("devices", []):
                    incident_id = inc["id"]
                    break
            if incident_id is None:
                title = f"Ruckler gemeldet{where}" + (f" ({note[:60]})" if note else "")
                incident_id = repo_incidents.open_incident(
                    title, "user_marker", None,
                    {"key": f"user_marker:{event_id}", "marker": True,
                     "devices": list(dict.fromkeys([d for d in [device_name] if d] + chain_names)),
                     "affected": [d for d in [device_name] if d], "floors": [agent.floor] if agent and agent.floor
                     else [], "last_seen_ts": now, "level": "warning", "area": "agents",
                     "evidence": [{"kind": "rule", "text": f"Vom Nutzer gemeldet, Diagnose zu dem Zeitpunkt: "
                                   f"{diag['text']}", "event_id": event_id, "ts": now, "value": None,
                                   "unit": None}]},
                    opened_ts=now)
        if event_id:
            repo_incidents.attach_events(incident_id, [event_id])
        inc = repo_incidents.get(incident_id) or {"scope": {}}
        relevant = _marker_context(context, inc, top, chain_names)
        repo_incidents.attach_events(incident_id, [e["id"] for e in relevant])

        # Agenten, die jetzt messen und eine Traceroute schicken sollen (je measure_now {"trigger": "mark"}
        # und traceroute {"target", "trigger": "mark"}):
        # - Gerät ist ein bekannter Agent -> nur dieser (ist er gerade still, liegt der Auftrag bereit,
        #   bis er wieder meldet oder nach 600 s verfällt),
        # - sonst die aktiven Agenten (auffällige zuerst, höchstens MAX_MARK_AGENTS). Ein unbekannter
        #   device_name bekommt zusätzlich eigene Aufträge: Das ist meist ein neuer Agent, der den Marker
        #   selbst setzt und sonst glauben würde, der Server habe die Traceroute schon angestoßen.
        if device_name and device_name in snap.agents:
            targets = [device_name]
        else:
            active = sorted(snap.active_agents(), key=lambda a: (not a.troubled, a.name))
            targets = [a.name for a in active[:MAX_MARK_AGENTS]]
            if device_name:
                targets = [device_name] + [t for t in targets if t != device_name]
        commands = []
        for name in targets:
            commands.append(repo_agent_commands.create(name, "measure_now", {"trigger": "mark"}))
        commands += _request_traces(snap, targets, "mark", force=True)
        return {"status": "ok", "ts": now, "event_id": event_id, "context_count": len(relevant),
                "incident_id": incident_id, "commands": commands}
