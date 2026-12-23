"""Regelwerk der Diagnose.

Jede Regel bekommt einen Snapshot und liefert null oder mehr Befunde (Finding).
Ein Befund nennt eine wahrscheinliche Ursache mit Ort, betroffenen Geräten,
Belegen und einer Konfidenz (0..1). Die Konfidenz ist eine Gewichtung, kein
Beweis: Grundwert der Regel plus Zuschläge für jeden unabhängigen Beleg.

Regeln (cause_rule):
  device_offline       UniFi-Gerät offline, Geräte dahinter betroffen
  gateway_reboot       Router hat neu gestartet
  uplink_saturated     Uplink eines Switches/APs ausgelastet + Latenz/Verlust bei Agenten dahinter
  wifi_congestion_ap   Kanalauslastung eines AP hoch + Probleme bei Clients dieses AP
  wifi_quality_ap      WLAN-Zufriedenheit eines AP niedrig
  port_errors          Port-Fehler, Link getrennt oder Link-Geschwindigkeit gefallen an einem
                       Switch + Agenten dahinter betroffen
  gateway_overload     Router-CPU/-Speicher/-Temperatur hoch + mehrere Agenten betroffen
  wan_outside          Internet auffällig, Heimnetz (Gateway-Ping) unauffällig -> draußen
  common_segment       mehrere Agenten gleichzeitig, gemeinsame Stelle (AP, Switch, Etage)
  weak_signal          schwaches WLAN-Signal am betroffenen Gerät
  roaming_pingpong     Gerät springt zwischen Access Points
  single_device        nur ein Gerät betroffen, andere unauffällig
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from nc.core.grading import LEVEL_ORDER, worst
from nc.diagnosis.snapshot import AgentState, Snapshot

BAND_FROM_RADIO = {"ng": "2.4", "na": "5", "6e": "6", "wifi0": None, "wifi1": None}


@dataclass
class Evidence:
    kind: str                       # event | metric | traceroute | rule
    text: str
    event_id: Optional[int] = None
    ts: Optional[float] = None
    value: Optional[float] = None
    unit: Optional[str] = None

    def as_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "event_id": self.event_id, "ts": self.ts,
                "value": self.value, "unit": self.unit}


@dataclass
class Finding:
    cause_rule: str
    key: str                        # eindeutiger Ort, z. B. "uplink_saturated:aa:bb:..."
    level: str                      # warning | critical
    confidence: float
    title: str                      # "Uplink von Switch EG zu 93 % ausgelastet"
    area: str                       # agents | lan | wlan | gateway | internet
    affected: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    scope: dict = field(default_factory=dict)
    event_ids: list[int] = field(default_factory=list)
    since_ts: Optional[float] = None
    agents: list[str] = field(default_factory=list)     # betroffene Agenten (für Traceroute)

    @property
    def rank(self) -> tuple:
        # Konfidenz zählt am meisten, ein kritischer Befund wiegt etwas schwerer.
        return (round(self.confidence + (0.1 if self.level == "critical" else 0), 3), self.confidence)


def clamp(x: float, lo: float = 0.05, hi: float = 0.95) -> float:
    return round(max(lo, min(hi, x)), 2)


def _agent_evidence(agents: list[AgentState]) -> list[Evidence]:
    out = []
    for a in agents[:4]:
        t = a.worst_target()
        out.append(Evidence("metric", f"{a.name}: {a.problem_text()}",
                            value=(t.loss_percent if t and t.loss_percent else (t.latency_ms if t else None)),
                            unit=("%" if t and t.loss_percent else ("ms" if t else None))))
        for e in a.events[-1:]:
            out.append(Evidence("event", e["message"], event_id=e["id"], ts=e["ts"]))
    return out


def _event_evidence(events: list[dict], limit: int = 3) -> list[Evidence]:
    return [Evidence("event", e["message"], event_id=e["id"], ts=e["ts"]) for e in events[-limit:]]


def _since(events: list[dict], agents: list[AgentState]) -> Optional[float]:
    ts = [e["ts"] for e in events] + [e["ts"] for a in agents for e in a.events]
    return min(ts) if ts else None


def _agents_by_floor(snap: Snapshot, floor: Optional[str], wireless_only: bool = False) -> list[AgentState]:
    if not floor:
        return []
    return [a for a in snap.active_agents() if a.floor == floor and not a.chain
            and (a.is_wireless or not wireless_only)]


def _level(*levels: str) -> str:
    lvl = worst([x for x in levels if x in ("warning", "critical")], default="warning")
    return lvl


def _sev_level(events: list[dict]) -> str:
    return "critical" if any(e["severity"] == "critical" for e in events) else "warning"


def _group_by_device(events: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in events:
        out.setdefault(e["device_name"] or "?", []).append(e)
    return out


# --------------------------------------------------------------------------- Regeln

def rule_device_offline(snap: Snapshot) -> list[Finding]:
    findings = []
    offline: dict[str, list[dict]] = {}
    for name, evs in _group_by_device(snap.events_of("device_offline")).items():
        offline[snap.mac_by_name(name) or name] = evs
    for mac, d in snap.devices.items():
        if d.get("state") not in (None, 1) and snap.now - (d.get("ts") or 0) < 300:
            offline.setdefault(mac, [])
    for mac, evs in offline.items():
        name = snap.label_of(mac) if mac in snap.devices else mac
        behind = [a for a in snap.agents_behind(mac)] if mac in snap.devices else []
        hit = [a for a in behind if a.troubled or a.stale]
        conf = 0.6 + (0.25 if hit else 0) + (0.05 if evs else 0)
        ev = _event_evidence(evs) or [Evidence("metric", f"{name}: Status nicht 'online'")]
        findings.append(Finding(
            "device_offline", f"device_offline:{mac}", "critical", clamp(conf), f"{name} ist offline", "lan",
            affected=[name] + [a.name for a in hit], evidence=ev + _agent_evidence(hit),
            scope={"devices": [name] + [a.name for a in hit], "nodes": [mac],
                   "floors": [f for f in {snap.floor_of_device(mac)} if f]},
            event_ids=[e["id"] for e in evs], since_ts=_since(evs, []), agents=[a.name for a in hit if not a.stale]))
    return findings


def rule_gateway_reboot(snap: Snapshot) -> list[Finding]:
    evs = snap.events_of("gateway_reboot")
    if not evs:
        return []
    hit = [a for a in snap.agents.values() if any(e["category"] == "disconnect" for e in a.events)]
    name = evs[-1]["device_name"] or "Router"
    return [Finding("gateway_reboot", "gateway_reboot", "critical", clamp(0.6 + (0.2 if hit else 0)),
                    f"Router '{name}' hat neu gestartet", "gateway",
                    affected=[name] + [a.name for a in hit], evidence=_event_evidence(evs) + _agent_evidence(hit),
                    scope={"devices": [name] + [a.name for a in hit]}, event_ids=[e["id"] for e in evs],
                    since_ts=_since(evs, hit))]


def rule_uplink_saturated(snap: Snapshot) -> list[Finding]:
    """Konzept Abschnitt 10: Uplink X ausgelastet und gleichzeitig Latenz/Verlust bei Agenten hinter X."""
    findings = []
    sat_events = _group_by_device(snap.events_of("lan_saturation"))
    for up in snap.uplinks:
        if up["level"] not in ("warning", "critical"):
            continue
        mac = up["device_mac"]
        name = snap.label_of(mac)
        behind = snap.agents_behind(mac)
        hit = [a for a in behind if a.troubled]
        if not hit:
            continue            # Auslastung allein ist keine Ruckler-Ursache, nur ein Hinweis (Bereich LAN)
        healthy = [a for a in behind if not a.troubled and not a.stale]
        util = up["utilization_pct"]
        conf = 0.55 + (0.15 if up["level"] == "critical" else 0) + min(0.15, 0.08 * len(hit)) \
            - (0.1 if healthy and len(healthy) >= len(hit) else 0)
        direction = "Download" if (up["rx_bps"] or 0) >= (up["tx_bps"] or 0) else "Upload"
        evs = sat_events.get(snap.name_of(mac), [])
        ev = [Evidence("metric", f"Auslastung Uplink {name} ({direction})", ts=up["ts"], value=util, unit="%"),
              Evidence("rule", "Uplink ausgelastet und gleichzeitig Latenz/Verlust bei Geräten dahinter")]
        findings.append(Finding(
            "uplink_saturated", f"uplink_saturated:{mac}", _level(up["level"], *(a.level for a in hit)),
            clamp(conf), f"Uplink von {name} zu {util:.0f} % ausgelastet", "lan",
            affected=[name] + [a.name for a in hit], evidence=ev + _event_evidence(evs, 1) + _agent_evidence(hit),
            scope={"devices": [name] + [a.name for a in hit], "nodes": [mac], "uplink": mac,
                   "floors": sorted({f for f in [snap.floor_of_device(mac)] + [a.floor for a in hit] if f})},
            event_ids=[e["id"] for e in evs] + [e["id"] for a in hit for e in a.events],
            since_ts=_since(evs, hit), agents=[a.name for a in hit]))
    return findings


def _ap_findings(snap: Snapshot, category: str, rule: str, metric_key: str, base: float) -> list[Finding]:
    findings = []
    for ap_name, evs in _group_by_device(snap.events_of(category)).items():
        mac = snap.mac_by_name(ap_name)
        floor = evs[-1].get("floor") or (snap.floor_of_device(mac) if mac else None)
        if mac:
            behind = snap.agents_behind(mac)
            via = "topology"
        else:
            behind = []
            via = None
        if not behind:
            behind = _agents_by_floor(snap, floor, wireless_only=True)
            via = "floor" if behind else None
        hit = [a for a in behind if a.troubled]
        last = evs[-1]
        detail = last.get("detail") or {}
        value = detail.get(metric_key)
        radio = detail.get("radio") or ""
        band = detail.get("band") or BAND_FROM_RADIO.get(str(radio).lower())
        conf = base + (0.25 if hit and via == "topology" else 0.1 if hit else 0) \
            + (0.1 if _sev_level(evs) == "critical" else 0) + (0.05 if len(evs) >= 3 else 0)
        label = snap.label_of(mac) if mac else ap_name
        band_txt = f" ({band.replace('.', ',')} GHz)" if band else ""
        if rule == "wifi_congestion_ap":
            title = f"{label}: Kanal{band_txt} zu {value:.0f} % ausgelastet" if value is not None \
                else f"{label}: WLAN-Kanal{band_txt} überlastet"
            unit = "%"
            metric_text = f"Kanalauslastung{band_txt}"
        else:
            title = f"{label}: WLAN-Qualität{band_txt} nur {value:.0f} %" if value is not None \
                else f"{label}: schlechte WLAN-Qualität{band_txt}"
            unit = "%"
            metric_text = f"WLAN-Zufriedenheit{band_txt}"
        ev = [Evidence("metric", metric_text, ts=last["ts"], value=value, unit=unit)] + _event_evidence(evs, 2)
        findings.append(Finding(
            rule, f"{rule}:{mac or ap_name}", _level(_sev_level(evs), *(a.level for a in hit)), clamp(conf),
            title, "wlan", affected=[label] + [a.name for a in hit], evidence=ev + _agent_evidence(hit),
            scope={"devices": [ap_name] + [a.name for a in hit], "nodes": [mac] if mac else [], "aps": [mac or ap_name],
                   "floor": floor, "floors": [floor] if floor else [], "band": band},
            event_ids=[e["id"] for e in evs] + [e["id"] for a in hit for e in a.events],
            since_ts=_since(evs, hit), agents=[a.name for a in hit]))
    return findings


def rule_wifi_congestion_ap(snap: Snapshot) -> list[Finding]:
    return _ap_findings(snap, "wifi_congestion", "wifi_congestion_ap", "cu_total", 0.45)


def rule_wifi_quality_ap(snap: Snapshot) -> list[Finding]:
    return _ap_findings(snap, "wifi_quality", "wifi_quality_ap", "satisfaction", 0.35)


#: Titel des Befunds, wenn an einem Switch nur eine Art von Port-Ereignis vorliegt.
PORT_FINDING_TEXT = {"port_errors": "Übertragungsfehler", "port_down": "Link getrennt",
                     "port_speed": "Link-Geschwindigkeit gefallen (Kabel prüfen)"}


def rule_port_errors(snap: Snapshot) -> list[Finding]:
    findings = []
    for sw_name, evs in _group_by_device(snap.events_of("port_errors", "port_down", "port_speed")).items():
        mac = snap.mac_by_name(sw_name)
        behind = snap.agents_behind(mac) if mac else []
        hit = [a for a in behind if a.troubled]
        ports = sorted({(e.get("detail") or {}).get("port_idx") for e in evs} - {None})
        direct = [a for a in hit if a.switch_port in ports and a.chain and a.chain[0] == mac]
        conf = 0.35 + (0.2 if hit else 0) + (0.2 if direct else 0) + (0.05 if len(evs) >= 3 else 0)
        label = snap.label_of(mac) if mac else sw_name
        port_txt = f" Port {', '.join(str(p) for p in ports)}" if ports else ""
        kinds = {e["category"] for e in evs}
        what = PORT_FINDING_TEXT.get(next(iter(kinds)), "Übertragungsfehler") if len(kinds) == 1 \
            else "Übertragungsfehler"
        findings.append(Finding(
            "port_errors", f"port_errors:{mac or sw_name}", _level(_sev_level(evs), *(a.level for a in hit)),
            clamp(conf), f"{label}{port_txt}: {what}", "lan",
            affected=[label] + [a.name for a in hit], evidence=_event_evidence(evs) + _agent_evidence(hit),
            scope={"devices": [sw_name] + [a.name for a in hit], "nodes": [mac] if mac else [], "ports": ports,
                   "switches": [mac or sw_name]},
            event_ids=[e["id"] for e in evs] + [e["id"] for a in hit for e in a.events],
            since_ts=_since(evs, hit), agents=[a.name for a in hit]))
    return findings


def rule_gateway_overload(snap: Snapshot) -> list[Finding]:
    levels = snap.gateway.get("levels") or {}
    if not snap.settings.get("monitor_gateway", True):
        return []
    bad = {k: v for k, v in levels.items() if k in ("cpu", "mem", "temp") and v in ("warning", "critical")}
    evs = snap.events_of("gateway_load")
    if not bad and not evs:
        return []
    hit = [a for a in snap.troubled_agents() if a.bad("local") or a.bad("internet")]
    labels = {"cpu": ("CPU", "%"), "mem": ("Speicher", "%"), "temp": ("Temperatur", "°C")}
    ev = [Evidence("metric", f"Router-{labels[k][0]}", value=snap.gateway.get(k), unit=labels[k][1])
          for k in bad]
    worst_key = max(bad, key=lambda k: LEVEL_ORDER[bad[k]]) if bad else None
    what = labels[worst_key][0] if worst_key else "Last"
    conf = 0.4 + (0.1 if "critical" in bad.values() else 0) + (0.25 if len(hit) >= 2 else 0.1 if hit else 0)
    return [Finding("gateway_overload", "gateway_overload",
                    _level(*bad.values(), _sev_level(evs) if evs else "warning", *(a.level for a in hit)),
                    clamp(conf), f"Router überlastet ({what} hoch)", "gateway",
                    affected=["Router"] + [a.name for a in hit],
                    evidence=ev + _event_evidence(evs, 2) + _agent_evidence(hit),
                    scope={"devices": ["Router", "Gateway"] + [a.name for a in hit]},
                    event_ids=[e["id"] for e in evs], since_ts=_since(evs, hit), agents=[a.name for a in hit])]


def rule_wan_outside(snap: Snapshot) -> list[Finding]:
    """Drinnen oder draußen: Internet auffällig, Heimnetz (Gateway) unauffällig."""
    troubled = snap.troubled_agents()
    inet_bad = [a for a in troubled if a.bad("internet") and not a.bad("local")]
    local_bad = [a for a in troubled if a.bad("local")]
    with_local = [a for a in inet_bad if a.has("local")]
    srv_inet = snap.server_pings.get("Internet", {})
    srv_local = snap.server_pings.get("Gateway", {})
    srv_says_wan = srv_inet.get("level") in ("warning", "critical") and srv_local.get("level") == "ok"
    wan_events = snap.events_of("wan_latency", "wan_status", "bridge_alert")
    wan_ctx_bad = bool(snap.wan and (snap.wan.get("up") is False or (snap.wan.get("loss_percent") or 0) >= 2))
    if not (inet_bad or srv_says_wan or wan_events or wan_ctx_bad):
        return []
    if local_bad and len(local_bad) >= len(inet_bad) and not (srv_says_wan or wan_ctx_bad):
        return []           # das Heimnetz selbst ist auffällig, kein klarer Fall für draußen
    conf = 0.35
    ev: list[Evidence] = []
    if with_local:
        conf += 0.15 + min(0.15, 0.05 * len(with_local))
        ev.append(Evidence("rule", "Internet-Ziel auffällig, Gateway-Ziel vom selben Gerät unauffällig"))
    elif inet_bad:
        conf += 0.05
    if srv_says_wan:
        conf += 0.15
        ev.append(Evidence("metric", "Dauerping des Servers ins Internet", value=srv_inet.get("rtt"), unit="ms"))
    if wan_events:
        conf += 0.1
        ev += _event_evidence(wan_events, 2)
    if wan_ctx_bad:
        conf += 0.1
        src = "Speed-Monitor" if snap.wan.get("source") in ("speed_monitor", "webhook") else "Gateway"
        ev.append(Evidence("metric", f"Internet-Verlust laut {src}", ts=snap.wan.get("ts"),
                           value=snap.wan.get("loss_percent"), unit="%"))
    if local_bad:
        conf -= 0.15
    if srv_says_wan and not (inet_bad or wan_events or wan_ctx_bad):
        # Nur der Dauerping des Servers spricht dafür: allein reicht das für keinen sicheren Fall,
        # nur ein anhaltender Ausfall (kritisch) hebt ihn knapp über die Schwelle.
        conf = 0.35 + (0.1 if srv_inet.get("level") == "critical" else 0)
    home_bad = bool(local_bad) or srv_local.get("level") in ("warning", "critical")
    title = "Internetleitung (draußen) gestört" if home_bad else "Internetleitung (draußen), Heimnetz unauffällig"
    level = _level(*(a.level for a in inet_bad), _sev_level(wan_events) if wan_events else "warning",
                   srv_inet.get("level", "warning"), "critical" if wan_ctx_bad and snap.wan.get("up") is False
                   else "warning")
    return [Finding("wan_outside", "wan_outside", level, clamp(conf), title, "internet",
                    affected=["Internet"] + [a.name for a in inet_bad], evidence=ev + _agent_evidence(inet_bad),
                    scope={"devices": ["Internet", "Gateway"] + [a.name for a in inet_bad], "outside": True},
                    event_ids=[e["id"] for e in wan_events] + [e["id"] for a in inet_bad for e in a.events],
                    since_ts=_since(wan_events, inet_bad), agents=[a.name for a in inet_bad])]


def rule_common_segment(snap: Snapshot) -> list[Finding]:
    """Mehrere Agenten gleichzeitig betroffen: gemeinsame Stelle im Netz suchen."""
    troubled = [a for a in snap.troubled_agents() if a.bad("local") or not a.has("local") or a.events]
    if len(troubled) < 2:
        return []
    names = [a.name for a in troubled]
    since_ts = _since([], troubled)
    chains = [a.chain for a in troubled if a.chain]
    if len(chains) == len(troubled):
        common = [m for m in chains[0] if all(m in c for c in chains[1:])]
        if common:
            node = common[0]                    # tiefste gemeinsame Stelle
            kind = snap.kind_of(node)
            behind = snap.agents_behind(node)
            healthy = [a for a in behind if not a.troubled and not a.stale]
            conf = 0.45 + min(0.25, 0.1 * (len(troubled) - 1)) - (0.2 if healthy else 0) \
                - (0.1 if kind == "gateway" else 0)
            label = snap.label_of(node)
            return [Finding(
                "common_segment", f"common_segment:{node}", _level(*(a.level for a in troubled)), clamp(conf),
                f"Gemeinsame Stelle {label}: {len(troubled)} Geräte gleichzeitig betroffen",
                "wlan" if kind == "ap" else "lan", affected=[label] + names,
                evidence=[Evidence("rule", f"Alle betroffenen Geräte hängen an {label}"
                                   + (f", {len(healthy)} andere dort unauffällig" if healthy else ""))]
                + _agent_evidence(troubled),
                scope={"devices": [snap.name_of(node)] + names, "nodes": [node],
                       "floors": sorted({a.floor for a in troubled if a.floor})},
                event_ids=[e["id"] for a in troubled for e in a.events], since_ts=since_ts, agents=names)]
    floors = {a.floor for a in troubled}
    if len(floors) == 1 and None not in floors:
        floor = floors.pop()
        others = [a for a in snap.active_agents() if a.floor == floor and not a.troubled]
        elsewhere_ok = [a for a in snap.active_agents() if a.floor != floor and not a.troubled]
        conf = 0.35 + min(0.2, 0.08 * (len(troubled) - 1)) + (0.1 if elsewhere_ok else 0) - (0.15 if others else 0)
        return [Finding(
            "common_segment", f"common_segment:floor:{floor}", _level(*(a.level for a in troubled)), clamp(conf),
            f"Etage {floor}: {len(troubled)} Geräte gleichzeitig betroffen", "lan", affected=[floor] + names,
            evidence=[Evidence("rule", f"Betroffen sind nur Geräte im {floor}"
                               + (", andere Etagen unauffällig" if elsewhere_ok else ""))] + _agent_evidence(troubled),
            scope={"devices": names, "floor": floor, "floors": [floor]},
            event_ids=[e["id"] for a in troubled for e in a.events], since_ts=since_ts, agents=names)]
    if all(a.bad("local") for a in troubled) and len(floors) > 1:
        return [Finding(
            "common_segment", "common_segment:core", _level(*(a.level for a in troubled)),
            clamp(0.4 + min(0.15, 0.05 * len(troubled))),
            "Mehrere Bereiche gleichzeitig betroffen: zentrale Stelle (Router oder Haupt-Switch)", "lan",
            affected=names, evidence=[Evidence("rule", "Gateway-Ping auf mehreren Etagen gleichzeitig auffällig")]
            + _agent_evidence(troubled), scope={"devices": names, "floors": sorted(f for f in floors if f)},
            event_ids=[e["id"] for a in troubled for e in a.events], since_ts=since_ts, agents=names)]
    return []


def rule_weak_signal(snap: Snapshot) -> list[Finding]:
    s = snap.settings
    findings = []
    signal_events = _group_by_device(snap.events_of("wifi_signal"))
    for a in snap.active_agents():
        weak_lvl = None
        if a.rssi_dbm is not None:
            if a.rssi_dbm <= s["wifi_rssi_crit_dbm"]:
                weak_lvl = "critical"
            elif a.rssi_dbm <= s["wifi_rssi_warn_dbm"]:
                weak_lvl = "warning"
        elif a.signal_percent is not None and a.signal_percent < 50:
            weak_lvl = "critical" if a.signal_percent < 30 else "warning"
        evs = signal_events.get(a.name, [])
        if weak_lvl is None and not evs:
            continue
        if not a.troubled:
            continue
        neighbours = [o for o in snap.active_agents() if o is not a and o.chain and a.chain
                      and o.chain[0] == a.chain[0]]
        conf = 0.5 + (0.15 if weak_lvl == "critical" else 0) + (0.05 if evs else 0) \
            + (0.1 if neighbours and not any(o.troubled for o in neighbours) else 0)
        val = f"{a.rssi_dbm} dBm" if a.rssi_dbm is not None else (
            f"{a.signal_percent} %" if a.signal_percent is not None else "schwach")
        ev = [Evidence("metric", f"WLAN-Signal {a.name}", value=a.rssi_dbm if a.rssi_dbm is not None
                       else a.signal_percent, unit="dBm" if a.rssi_dbm is not None else "%")]
        findings.append(Finding(
            "weak_signal", f"weak_signal:{a.name}", _level(weak_lvl or "warning", a.level), clamp(conf),
            f"Schwaches WLAN-Signal bei {a.name} ({val})", "wlan", affected=[a.name],
            evidence=ev + _event_evidence(evs, 1) + _agent_evidence([a]),
            scope={"devices": [a.name], "floors": [a.floor] if a.floor else [], "band": a.band},
            event_ids=[e["id"] for e in evs] + [e["id"] for e in a.events], since_ts=_since(evs, [a]),
            agents=[a.name]))
    return findings


def rule_roaming_pingpong(snap: Snapshot) -> list[Finding]:
    findings = []
    for name, evs in _group_by_device(snap.events_of("wifi_roaming")).items():
        agent = snap.agents.get(name)
        conf = 0.5 + (0.2 if agent and agent.troubled else 0) + (0.05 if len(evs) >= 2 else 0)
        findings.append(Finding(
            "roaming_pingpong", f"roaming_pingpong:{name}", _level("warning", agent.level if agent else "warning"),
            clamp(conf), f"{name} springt zwischen Access Points hin und her", "wlan", affected=[name],
            evidence=_event_evidence(evs) + (_agent_evidence([agent]) if agent and agent.troubled else []),
            scope={"devices": [name]}, event_ids=[e["id"] for e in evs], since_ts=_since(evs, []),
            agents=[name] if agent and agent.troubled else []))
    return findings


def rule_single_device(snap: Snapshot) -> list[Finding]:
    active = snap.active_agents()
    troubled = [a for a in active if a.troubled]
    if len(troubled) != 1 or len(active) < 2:
        return []
    a = troubled[0]
    healthy = len(active) - 1
    where = "beiden Zielen" if a.bad("local") and a.bad("internet") else "der Verbindung"
    return [Finding(
        "single_device", f"single_device:{a.name}", _level(a.level), clamp(0.35 + min(0.15, 0.05 * healthy)),
        f"Nur {a.name} betroffen: Ursache am Gerät selbst oder seiner Anbindung", "agents", affected=[a.name],
        evidence=[Evidence("rule", f"{healthy} andere Messgeräte unauffällig, Problem bei {where}")]
        + _agent_evidence([a]), scope={"devices": [a.name], "floors": [a.floor] if a.floor else []},
        event_ids=[e["id"] for e in a.events], since_ts=_since([], [a]), agents=[a.name])]


RULES: list[Callable[[Snapshot], list[Finding]]] = [
    rule_device_offline,
    rule_gateway_reboot,
    rule_uplink_saturated,
    rule_wifi_congestion_ap,
    rule_wifi_quality_ap,
    rule_port_errors,
    rule_gateway_overload,
    rule_wan_outside,
    rule_common_segment,
    rule_weak_signal,
    rule_roaming_pingpong,
    rule_single_device,
]


def evaluate(snap: Snapshot) -> list[Finding]:
    """Alle Regeln anwenden, bester Befund zuerst. Eine fehlerhafte Regel stoppt die anderen nicht."""
    import logging
    log = logging.getLogger("nc.diagnosis")
    findings: list[Finding] = []
    for rule in RULES:
        try:
            findings.extend(rule(snap))
        except Exception:   # noqa: BLE001 - eine Regel darf die Diagnose nicht lahmlegen
            log.exception("Diagnose-Regel %s fehlgeschlagen", rule.__name__)
    # Ein Gerät, das schon durch eine spezifischere Regel erklärt ist, braucht kein "single_device".
    explained = {n for f in findings if f.cause_rule != "single_device" and f.confidence >= 0.5 for n in f.agents}
    findings = [f for f in findings if not (f.cause_rule == "single_device" and set(f.agents) <= explained)]
    # "Heimnetz unauffällig" nur behaupten, wenn keine andere Regel drinnen etwas Belastbares findet.
    try:
        min_conf = float(snap.settings.get("diagnosis_min_confidence") or 0.4)
    except (TypeError, ValueError):
        min_conf = 0.4
    home = [f for f in findings if f.area != "internet" and f.confidence >= min_conf]
    for f in findings:
        if f.cause_rule == "wan_outside" and home:
            f.title = "Internetleitung (draußen) gestört"
            f.evidence.append(Evidence("rule", f"Heimnetz ebenfalls auffällig: {home[0].title}"))
    findings.sort(key=lambda f: f.rank, reverse=True)
    return findings
