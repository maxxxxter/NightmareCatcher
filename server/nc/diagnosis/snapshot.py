"""Momentaufnahme aller Daten, die die Diagnose braucht (nur lesend).

Die Regeln in rules.py arbeiten ausschließlich auf einem Snapshot. So lassen sie
sich in Tests mit handgebauten Daten prüfen, und eine Diagnose-Runde liest die
Datenbank nur einmal.
"""
from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass, field
from typing import Optional

from ncommon.floors import guess_floor

from nc.collectors.ping import check_targets
from nc.core import state
from nc.core.grading import LEVEL_ORDER, grade, worst
from nc.db import (
    repo_clients,
    repo_events,
    repo_lan_throughput,
    repo_measurements,
    repo_topology,
    repo_unifi,
    repo_wan_context,
)
from nc.settings import store as settings

# Ereignisse und Messwerte aus diesem Fenster zählen als "gerade eben".
WINDOW_SECONDS = 600
# Durchsatz-Werte, die älter sind, gelten als veraltet.
LAN_MAX_AGE = 180
# Dauerping des Servers: Verlust zählt erst ab so vielen verlorenen Pings im Fenster (1 von 60 = 1,7 %
# läge sonst schon über loss_percent_warn), kritisch erst ab so vielen Timeouts in Folge.
SERVER_PING_MIN_LOST = 3
SERVER_PING_CRIT_TIMEOUTS = 3
# Kategorien, die die Diagnose selbst erzeugt oder die nur Kontext sind.
DERIVED_CATEGORIES = {"diagnosis", "user_marker", "traceroute", "device_renamed", "notify_failed", "system"}
AGENT_PROBLEM_CATEGORIES = {"packet_loss", "jitter", "disconnect", "wifi_signal"}

UNIFI_TYPE = {"ugw": "gateway", "udm": "gateway", "uxg": "gateway", "usw": "switch", "uap": "ap"}
TYPE_LABEL = {"gateway": "Router", "switch": "Switch", "ap": "Access Point"}


@dataclass
class TargetState:
    label: str
    ip: Optional[str]
    kind: str                       # "local" | "internet"
    loss_percent: float
    latency_ms: Optional[float]
    jitter_ms: Optional[float]
    level: str


@dataclass
class AgentState:
    name: str
    floor: Optional[str]
    connection_type: Optional[str]
    rssi_dbm: Optional[int]
    signal_percent: Optional[int]
    band: Optional[str]
    bssid: Optional[str]
    age_seconds: float
    targets: list[TargetState] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)      # Agent-Ereignisse im Fenster
    chain: list[str] = field(default_factory=list)        # MACs vom nächsten Gerät (AP/Switch) bis zum Gateway
    switch_port: Optional[int] = None

    @property
    def stale(self) -> bool:
        return not self.targets

    @property
    def is_wireless(self) -> bool:
        ct = (self.connection_type or "").lower()
        if ct in ("lan", "ethernet", "kabel"):
            return False
        return ct in ("wlan", "wifi", "wireless") or self.rssi_dbm is not None or self.signal_percent is not None

    @property
    def level(self) -> str:
        levels = [t.level for t in self.targets]
        for e in self.events:
            levels.append("critical" if e["severity"] == "critical" else "warning")
        return worst(levels, default="unknown")

    @property
    def troubled(self) -> bool:
        return self.level in ("warning", "critical")

    def bad(self, kind: str) -> bool:
        return any(t.kind == kind and t.level in ("warning", "critical") for t in self.targets)

    def has(self, kind: str) -> bool:
        return any(t.kind == kind for t in self.targets)

    def worst_target(self) -> Optional[TargetState]:
        bad = [t for t in self.targets if t.level in ("warning", "critical")]
        if not bad:
            return None
        return max(bad, key=lambda t: (LEVEL_ORDER[t.level], t.loss_percent, t.latency_ms or 0))

    def problem_text(self) -> str:
        t = self.worst_target()
        if t is None:
            if self.events:
                return self.events[-1]["message"]
            return "unauffällig"
        parts = []
        if t.loss_percent >= 0.5:
            parts.append(f"{t.loss_percent:.0f} % Verlust")
        if t.latency_ms is not None:
            parts.append(f"{t.latency_ms:.0f} ms")
        if t.jitter_ms:
            parts.append(f"Jitter {t.jitter_ms:.0f} ms")
        return f"{t.label}: " + ", ".join(parts)


@dataclass
class Snapshot:
    now: float
    settings: dict
    agents: dict[str, AgentState]
    events: list[dict]                      # Ereignisse im Fenster, aufsteigend, mit detail
    devices: dict[str, dict]                # UniFi-Geräte nach MAC
    parents: dict[str, Optional[str]]       # Topologie child -> parent
    ports: dict[str, Optional[int]]         # Topologie child -> Port am parent
    uplinks: list[dict]                     # letzte Uplink-Werte (frisch) mit utilization_pct
    gateway: dict                           # state.gateway_health
    server_pings: dict[str, dict]           # Label -> {"rtt", "level", "loss_percent"}
    wan: Optional[dict]                     # letzter wan_context-Eintrag (frisch)

    # ------------------------------------------------------------------ Hilfen
    def name_of(self, mac: Optional[str]) -> str:
        if not mac:
            return "?"
        d = self.devices.get(mac)
        return (d or {}).get("device_name") or mac

    def kind_of(self, mac: str) -> str:
        d = self.devices.get(mac) or {}
        return UNIFI_TYPE.get((d.get("device_type") or "").lower(), "unknown")

    def label_of(self, mac: str) -> str:
        """'Switch EG' bleibt so; ein Name ohne Typ bekommt ihn vorangestellt."""
        name = self.name_of(mac)
        kind_label = TYPE_LABEL.get(self.kind_of(mac))
        if kind_label and not any(w in name.lower() for w in ("switch", "ap", "access", "router", "udm", "usw",
                                                              "uap", "gateway", "u6", "u7")):
            return f"{kind_label} {name}"
        return name

    def floor_of_device(self, mac: str) -> Optional[str]:
        d = self.devices.get(mac) or {}
        return d.get("floor") or guess_floor(d.get("device_name"))

    def mac_by_name(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        for mac, d in self.devices.items():
            if d.get("device_name") == name:
                return mac
        return None

    def ancestors(self, mac: Optional[str]) -> list[str]:
        chain, seen = [], set()
        while mac and mac not in seen:
            seen.add(mac)
            chain.append(mac)
            mac = self.parents.get(mac)
        return chain

    def agents_behind(self, mac: str) -> list[AgentState]:
        return [a for a in self.agents.values() if mac in a.chain]

    def active_agents(self) -> list[AgentState]:
        return [a for a in self.agents.values() if not a.stale]

    def troubled_agents(self) -> list[AgentState]:
        return [a for a in self.active_agents() if a.troubled]

    def events_of(self, *categories: str, min_severity: str = "warning") -> list[dict]:
        rank = {"info": 0, "warning": 1, "critical": 2}
        return [e for e in self.events
                if e["category"] in categories and rank.get(e["severity"], 0) >= rank[min_severity]]

    def has_data(self) -> bool:
        return bool(self.agents or self.devices or self.gateway or self.server_pings or self.wan)


def target_kind(label: str, ip: Optional[str], s: dict) -> str:
    """local = Heimnetz (Gateway & Co.), internet = alles hinter dem Gateway."""
    low = (label or "").lower()
    if ip and ip == s.get("ping_target_local"):
        return "local"
    if ip and ip == s.get("ping_target_internet"):
        return "internet"
    if any(w in low for w in ("gateway", "router", "lan", "heimnetz")):
        return "local"
    if any(w in low for w in ("internet", "wan", "dns", "cloud")):
        return "internet"
    try:
        return "local" if ipaddress.ip_address(ip).is_private else "internet"
    except (ValueError, TypeError):
        return "internet"


# WLAN hat von Natur aus mehr Latenz zum Gateway als Kabel; die Gateway-Schwellen
# des Server-Dauerpings (Kabel) gelten für WLAN-Agenten mit diesem Faktor.
WIRELESS_LOCAL_FACTOR = 3


def _target_level(row: dict, kind: str, s: dict) -> str:
    loss_lvl = grade(row["loss_percent"], s["loss_percent_warn"], s["loss_percent_crit"])
    jitter_lvl = grade(row["jitter_ms"], s["jitter_ms_warn"], s["jitter_ms_crit"]) if row["jitter_ms"] else "ok"
    if kind == "local":
        wired = (row["connection_type"] or "").lower() in ("lan", "ethernet", "kabel")
        f = 1 if wired else WIRELESS_LOCAL_FACTOR
        lat_lvl = grade(row["avg_latency_ms"], s["ping_local_warn_ms"] * f, s["ping_local_crit_ms"] * f)
    else:
        lat_lvl = grade(row["avg_latency_ms"], s["ping_internet_warn_ms"], s["ping_internet_crit_ms"])
    if row["avg_latency_ms"] is None:
        lat_lvl = "ok"
    if row["sent_count"] and row["received_count"] == 0:
        return "critical"
    return worst([loss_lvl, jitter_lvl, lat_lvl])


WAN_DOWN_CATEGORIES = ("bridge_alert", "wan_status")


def _wan_ctx_up_ts(sources: tuple[str, ...]) -> float:
    """Zeitpunkt der letzten Meldung "Internet wieder da" (wan_context up=true) der Quellen, sonst 0."""
    best = 0.0
    for src in sources:
        w = repo_wan_context.latest(src, live_only=True)   # übernommene Historie hebt nichts auf
        if w and w.get("up") is True:
            best = max(best, float(w["ts"] or 0))
    return best


def recovered_wan_event_ids(events: list[dict]) -> set[int]:
    """Ausfall-Ereignisse einer WAN, die ein späteres Ende bereits aufgehoben hat.

    - Speed-Monitor (bridge_alert): Ein späteres Ende-Ereignis derselben WAN („WAN1 wieder online“,
      erkannt wie im Webhook) hebt frühere Warnungen/Ausfälle dieser WAN auf; ein Ende ohne WAN-Namen
      hebt alle auf. Ausfälle ohne WAN-Namen hebt zusätzlich ein späteres wan_context up=true des
      Speed-Monitors bzw. Webhooks auf. (Benannte WANs nicht: Bei Dual-WAN meldet der Speed-Monitor
      „up“, sobald irgendeine WAN läuft.)
    - Gateway (wan_status): ein späteres wan_context up=true des Gateways hebt sie auf.
    ``events`` aufsteigend nach Zeit.
    """
    from nc.bridge.webhook import detect_up      # spät importieren: bridge ist optionaler Teil
    cleared: set[int] = set()
    down: dict[str, list[dict]] = {}
    gateway_down: list[dict] = []
    for e in events:
        cat = e.get("category")
        if cat not in WAN_DOWN_CATEGORIES:
            continue
        if cat == "wan_status":
            if e["severity"] in ("warning", "critical"):
                gateway_down.append(e)
            continue
        d = e.get("detail") or {}
        wan = str(d.get("wan") or "")
        up = detect_up(str(d.get("title") or ""), str(d.get("message") or e.get("message") or ""),
                       d.get("content"))
        if up is True:
            for key in ([wan, ""] if wan else list(down)):
                cleared.update(x["id"] for x in down.pop(key, []))
        elif e["severity"] in ("warning", "critical"):
            down.setdefault(wan, []).append(e)
    if down.get(""):
        up_ts = _wan_ctx_up_ts(("speed_monitor", "webhook"))
        cleared.update(e["id"] for e in down[""] if up_ts > e["ts"])
    if gateway_down:
        up_ts = _wan_ctx_up_ts(("unifi_gateway",))
        cleared.update(e["id"] for e in gateway_down if up_ts > e["ts"])
    return cleared


def build(now: Optional[float] = None, window: int = WINDOW_SECONDS) -> Snapshot:
    now = now or time.time()
    s = settings.get_all(mask_secrets=False)
    since_ts = now - window

    # UniFi-Geräte und Topologie
    devices = {d["device_mac"]: d for d in repo_unifi.latest_devices()}
    parents: dict[str, Optional[str]] = {}
    ports: dict[str, Optional[int]] = {}
    for link in repo_topology.all_links():
        parents[link["child_mac"]] = link["parent_mac"]
        ports[link["child_mac"]] = link["port"]

    # Ereignisse im Fenster (mit detail, aufsteigend)
    # Übernommene Historie (P14, imported) ist kein aktuelles Geschehen: schon in der Abfrage
    # ausgeschlossen, damit sie das Limit nicht aufbraucht.
    events = list(reversed(repo_events.search(since_ts, until_ts=now, limit=2000, live_only=True)))
    events = [e for e in events if e["category"] not in DERIVED_CATEGORIES]
    cleared = recovered_wan_event_ids(events)
    events = [e for e in events if e["id"] not in cleared]

    snap = Snapshot(now=now, settings=s, agents={}, events=events, devices=devices, parents=parents, ports=ports,
                    uplinks=[], gateway=dict(state.gateway_health), server_pings={}, wan=None)

    # Agenten: letzter Stand je Ziel
    stale_after = s["stale_after_seconds"]
    # übernommene Historie (P14) zählt nicht, auch wenn sie jünger ist als der letzte Report
    for row in repo_measurements.latest_per_device_target(live_only=True):
        name = row["device_name"]
        agent = snap.agents.get(name)
        age = now - row["ts"]
        if agent is None:
            agent = snap.agents[name] = AgentState(
                name=name, floor=row["floor"] or None, connection_type=row["connection_type"],
                rssi_dbm=row["rssi_dbm"], signal_percent=row["wlan_signal_percent"], band=row["band"],
                bssid=row["bssid"], age_seconds=age)
        agent.age_seconds = min(agent.age_seconds, age)
        if age > stale_after:
            continue
        kind = target_kind(row["target_label"], row["target_ip"], s)
        agent.targets.append(TargetState(
            label=row["target_label"], ip=row["target_ip"], kind=kind,
            loss_percent=round(row["loss_percent"] or 0, 1), latency_ms=row["avg_latency_ms"],
            jitter_ms=row["jitter_ms"], level=_target_level(row, kind, s)))
    for e in events:
        if e["source"] == "agent" and e["category"] in AGENT_PROBLEM_CATEGORIES and e["device_name"] in snap.agents:
            if e["severity"] in ("warning", "critical"):
                snap.agents[e["device_name"]].events.append(e)

    # Wo hängen die Agenten? (Client-Tabelle aus Agent-Report bzw. UniFi-Collector)
    for agent in snap.agents.values():
        client = repo_clients.find_by_name(agent.name)
        if not client:
            continue
        first = client.get("ap_mac") or client.get("switch_mac")
        agent.chain = snap.ancestors(first)
        agent.switch_port = client.get("switch_port")

    # Interner Durchsatz: frische Uplink-Werte
    for row in repo_lan_throughput.latest(uplinks_only=True, live_only=True):
        if now - row["ts"] > LAN_MAX_AGE:
            continue
        util = repo_lan_throughput.utilization_pct(row["rx_bps"], row["tx_bps"], row["link_mbps"])
        snap.uplinks.append({**row, "utilization_pct": util,
                             "level": grade(util, s["lan_util_warn_pct"], s["lan_util_crit_pct"])})

    # Dauerping des Servers
    thresholds = {t["label"]: t for t in check_targets(s)}
    for label, buf in state.ping_samples.items():
        items = buf.items()
        if not items:
            continue
        recent = [x for x in items if now - x["ts"] <= 120] or items[-5:]
        last = recent[-1]
        lost = sum(1 for x in recent if x["rtt"] is None)
        t = thresholds.get(label)
        if t and not s.get(t["monitor_key"], True):
            continue
        loss = round(lost / len(recent) * 100, 1)
        trailing = 0                       # aufeinanderfolgende Timeouts bis jetzt
        for x in reversed(recent):
            if x["rtt"] is not None:
                break
            trailing += 1
        levels = []
        if trailing >= SERVER_PING_CRIT_TIMEOUTS:
            levels.append("critical")
        elif trailing:
            levels.append("warning")
        if t and last["rtt"] is not None:
            levels.append(grade(last["rtt"], t["warn"], t["crit"]))
        if t and lost >= SERVER_PING_MIN_LOST:          # einzelne verlorene Pings sind kein Befund
            levels.append(grade(loss, s["loss_percent_warn"], s["loss_percent_crit"]))
        level = worst(levels) if levels else "unknown"
        snap.server_pings[label] = {"rtt": last["rtt"], "loss_percent": loss, "samples": len(recent),
                                    "lost": lost, "timeouts_in_row": trailing,
                                    "level": level, "kind": "local" if label == "Gateway" else
                                    ("internet" if label == "Internet" else "watch")}

    # Internet-Kontext (Speed-Monitor bevorzugt)
    for source in ("speed_monitor", "webhook", "unifi_gateway"):
        w = repo_wan_context.latest(source, live_only=True)
        if w and now - w["ts"] <= 300:
            snap.wan = w
            break
    return snap
