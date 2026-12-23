"""Gesundheits-Ampel je Bereich und Etagen-Kacheln für die Übersicht."""
from __future__ import annotations

from ncommon.categories import AREAS, CATEGORIES, CATEGORY_TOGGLE
from ncommon.floors import FLOOR_LABELS

from nc.core.grading import LEVEL_ORDER, worst
from nc.diagnosis.snapshot import Snapshot

OVERVIEW_AREAS = ("agents", "lan", "wlan", "gateway", "internet")


class _Area:
    def __init__(self, key: str):
        self.key = key
        self.level = "unknown"
        self.reasons: list[tuple[int, str]] = []

    def ok(self) -> None:
        if self.level == "unknown":
            self.level = "ok"

    def bump(self, level: str, reason: str) -> None:
        if level not in ("warning", "critical"):
            self.ok()
            return
        self.reasons.append((LEVEL_ORDER[level], reason))
        if LEVEL_ORDER[level] > LEVEL_ORDER.get(self.level, -1):
            self.level = level

    def reason(self, default=None):
        if not self.reasons:
            return default
        self.reasons.sort(key=lambda x: -x[0])
        first = self.reasons[0][1]
        more = len({r for _, r in self.reasons}) - 1
        return first + (f" (+{more} weitere)" if more > 0 else "")


def _event_enabled(snap: Snapshot, category: str) -> bool:
    toggle = CATEGORY_TOGGLE.get(category)
    return not toggle or bool(snap.settings.get(toggle, True))


def areas(snap: Snapshot) -> list[dict]:
    s = snap.settings
    a = {k: _Area(k) for k in OVERVIEW_AREAS}

    # Agenten
    active = snap.active_agents()
    if s.get("monitor_agents", True):
        for ag in active:
            a["agents"].bump(ag.level, f"{ag.name}: {ag.problem_text()}")
        troubled = [x for x in active if x.troubled]
        if len(troubled) > 1:
            a["agents"].reasons = [(LEVEL_ORDER[worst([x.level for x in troubled])],
                                    f"{len(troubled)} Geräte auffällig")]
        silent = [x.name for x in snap.agents.values() if x.stale and x.age_seconds < 86400]
        if silent and not active:
            a["agents"].bump("warning", f"keine aktuellen Messungen ({', '.join(silent[:3])})")
        # WLAN-Signal der Agenten
        for ag in active:
            if ag.rssi_dbm is not None:
                if ag.rssi_dbm <= s["wifi_rssi_crit_dbm"]:
                    a["wlan"].bump("critical", f"{ag.name}: Signal {ag.rssi_dbm} dBm")
                elif ag.rssi_dbm <= s["wifi_rssi_warn_dbm"]:
                    a["wlan"].bump("warning", f"{ag.name}: Signal {ag.rssi_dbm} dBm")
                else:
                    a["wlan"].ok()

    # UniFi-Geräte
    if snap.devices:
        for mac, d in snap.devices.items():
            area = "wlan" if snap.kind_of(mac) == "ap" else "lan"
            if d.get("state") not in (None, 1) and snap.now - (d.get("ts") or 0) < 300:
                if s.get("monitor_ports", True):
                    a[area].bump("critical", f"{snap.label_of(mac)} offline")
            else:
                a[area].ok()

    # Interner Durchsatz
    if s.get("monitor_lan_throughput", True):
        for up in snap.uplinks:
            if up["utilization_pct"] is not None:
                a["lan"].bump(up["level"], f"Uplink {snap.label_of(up['device_mac'])} {up['utilization_pct']:.0f} %")

    # Dauerping des Servers
    for label, p in snap.server_pings.items():
        area = "internet" if p["kind"] == "internet" else "lan"
        if p["level"] == "unknown":
            continue
        txt = "keine Antwort" if p["rtt"] is None else f"{p['rtt']:.0f} ms"
        a[area].bump(p["level"], f"Ping {label}: {txt}")

    # Gateway
    if snap.gateway:
        levels = snap.gateway.get("levels") or {}
        if s.get("monitor_gateway", True):
            for key, label in (("cpu", "CPU"), ("mem", "Speicher"), ("temp", "Temperatur")):
                if key in levels:
                    a["gateway"].bump(levels[key], f"Router-{label} {snap.gateway.get(key)}")
        if s.get("monitor_wan", True):
            if "wan_latency" in levels:
                a["internet"].bump(levels["wan_latency"],
                                   f"Latenz am Gateway {snap.gateway.get('wan_latency_ms')} ms")
            ws = snap.gateway.get("wan_status")
            if ws and ws not in ("ok", "unknown"):
                a["internet"].bump("critical", f"WAN-Status {ws}")
            elif ws == "ok":
                a["internet"].ok()

    # Internet-Kontext (Speed-Monitor / Gateway)
    if snap.wan and s.get("monitor_wan", True):
        w = snap.wan
        src = "Speed-Monitor" if w.get("source") in ("speed_monitor", "webhook") else "Gateway"
        if w.get("up") is False:
            a["internet"].bump("critical", f"Internet getrennt (laut {src})")
        elif (w.get("loss_percent") or 0) >= s["loss_percent_crit"]:
            a["internet"].bump("critical", f"Internet-Verlust {w['loss_percent']:.0f} % (laut {src})")
        elif (w.get("loss_percent") or 0) >= s["loss_percent_warn"]:
            a["internet"].bump("warning", f"Internet-Verlust {w['loss_percent']:.0f} % (laut {src})")
        else:
            a["internet"].ok()

    # Ereignisse der letzten Minuten
    for e in snap.events:
        if e["severity"] not in ("warning", "critical") or not _event_enabled(snap, e["category"]):
            continue
        area = (CATEGORIES.get(e["category"]) or {}).get("area")
        if area in a and e["source"] != "agent":          # Agent-Ereignisse stecken schon im Agentenzustand
            a[area].bump(e["severity"], e["message"][:90])

    defaults = {"internet": "keine Daten (Speed-Monitor oder Gateway)", "agents": "keine Agenten verbunden",
                "lan": "keine Daten", "wlan": "keine Daten", "gateway": "keine Daten vom Router"}
    return [{"area": k, "label": AREAS[k], "level": a[k].level,
             "reason": a[k].reason(defaults[k] if a[k].level == "unknown" else None)} for k in OVERVIEW_AREAS]


def floors(snap: Snapshot, findings: list) -> list[dict]:
    tiles: dict[str, dict] = {}

    def tile(f: str) -> dict:
        return tiles.setdefault(f, {"floor": f, "level": "unknown", "devices": 0, "problems": 0, "reasons": []})

    for ag in snap.agents.values():
        if not ag.floor:
            continue
        t = tile(ag.floor)
        t["devices"] += 1
        if ag.stale:
            continue
        t["level"] = worst([t["level"], ag.level]) if t["level"] != "unknown" else ag.level
        if ag.troubled:
            t["problems"] += 1
            t["reasons"].append(f"{ag.name}: {ag.problem_text()}")
    for mac, d in snap.devices.items():
        f = snap.floor_of_device(mac)
        if not f:
            continue
        t = tile(f)
        t["devices"] += 1
        offline = d.get("state") not in (None, 1) and snap.now - (d.get("ts") or 0) < 300
        lvl = "critical" if offline else "ok"
        t["level"] = worst([t["level"], lvl]) if t["level"] != "unknown" else lvl
        if offline:
            t["problems"] += 1
            t["reasons"].append(f"{snap.label_of(mac)} offline")
    min_conf = float(snap.settings.get("diagnosis_min_confidence") or 0.4)   # wie engine.min_confidence
    for f in findings:
        for fl in (f.scope.get("floors") or []):
            if fl in tiles and f.confidence >= min_conf:
                t = tiles[fl]
                t["level"] = worst([t["level"], f.level])
                t["reasons"].insert(0, f.title)
    order = {f: i for i, f in enumerate(FLOOR_LABELS)}
    out = []
    for f in sorted(tiles, key=lambda x: (order.get(x, 99), x)):
        t = tiles[f]
        out.append({"floor": f, "level": t["level"], "devices": t["devices"], "problems": t["problems"],
                    "reason": t["reasons"][0] if t["reasons"] else None})
    return out
