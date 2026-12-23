"""Endgeräte (P7): GET /api/v2/clients und GET /api/v2/clients/{mac}.

Liest nur aus den Repos der Basis (clients, client_samples, measurements, events,
unifi_devices); die Latenz-Verteilung rechnet nc.diagnosis.latency (P3). Agenten ohne MAC-Adresse (ältere Agenten senden keine) erscheinen
mit der ID ``agent:<Name>``.
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Path, Query

from nc.api.models import ClientDetailOut, ClientListOut
from nc.collectors import ap_names
from nc.core import timerange
from nc.core.grading import grade, worst
from nc.core.registry import register_router
from nc.db import repo_clients, repo_events, repo_measurements, repo_unifi
from nc.db.conn import query
from nc.diagnosis import latency as p3_latency
from nc.settings import store as settings

router = APIRouter(tags=["clients"])
register_router(router)

AGENT_PREFIX = "agent:"
#: So lange gilt ein WLAN-Wert (RSSI) als aktuell.
SAMPLE_FRESH_S = 900
#: Zeitraum für latency_p95_ms in der Liste.
LIST_LATENCY_WINDOW_S = 3600
MAX_SAMPLES = 360


# --------------------------------------------------------------------------- Hilfen

def _r(v: Optional[float], digits: int = 1) -> Optional[float]:
    return None if v is None else round(v, digits)


def _preferred_target(targets: list[str]) -> Optional[str]:
    """Ziel für die Kurzanzeige: „Internet“, sonst das erste."""
    for t in targets:
        if "internet" in t.lower():
            return t
    return targets[0] if targets else None


def _agents(s: dict) -> dict[str, dict]:
    """Letzter Stand je Agent: {name_lower: {name, floor, level, targets, rssi, band, wired, bssid}}."""
    rows = repo_measurements.device_status(
        stale_after_seconds=s["stale_after_seconds"],
        loss_warn=s["loss_percent_warn"], loss_crit=s["loss_percent_crit"],
        jitter_warn=s["jitter_ms_warn"], jitter_crit=s["jitter_ms_crit"],
    )
    out: dict[str, dict] = {}
    for r in rows:
        a = out.setdefault(r["device_name"].lower(), {
            "name": r["device_name"], "floor": r["floor"], "levels": [], "targets": [],
            "rssi": r.get("rssi_dbm"), "band": r.get("band"), "bssid": r.get("bssid"),
            "wired": (r.get("connection_type") or "").lower() in ("lan", "ethernet", "kabel"),
            "age": r.get("age_seconds"),
        })
        a["levels"].append(r["level"])
        a["targets"].append(r["target_label"])
    for a in out.values():
        a["level"] = worst(a.pop("levels"), default="unknown")
    return out


def _latest_samples(since_ts: float) -> dict[str, dict]:
    rows = query(
        """SELECT s.* FROM client_samples s
           JOIN (SELECT mac, MAX(ts) AS m FROM client_samples WHERE ts >= ? GROUP BY mac) l
           ON s.mac = l.mac AND s.ts = l.m""", (since_ts,))
    return {r["mac"]: dict(r) for r in rows}


def _band(v) -> Optional[str]:
    if v is None or v == "":
        return None
    s = str(v).lower().replace("ghz", "").replace(",", ".").strip()
    return {"ng": "2.4", "na": "5", "6e": "6", "2": "2.4", "2.4": "2.4", "5": "5", "6": "6"}.get(s, s)


def _p95_recent(agent: dict, now: float) -> Optional[float]:
    target = _preferred_target(agent["targets"])
    if not target:
        return None
    rows = repo_measurements.series(agent["name"], target, now - LIST_LATENCY_WINDOW_S)
    lat = sorted(r["avg_latency_ms"] for r in rows if r.get("avg_latency_ms") is not None)
    return p3_latency.percentile(lat, 95)


def _summary(c: dict, agent: Optional[dict], sample: Optional[dict], names: dict, floors: dict,
             s: dict, now: float) -> dict:
    rssi = sample.get("rssi") if sample else None
    band = _band(sample.get("band")) if sample else None
    if agent and rssi is None and agent.get("rssi") is not None and not agent["wired"]:
        rssi, band = agent["rssi"], _band(agent.get("band"))
    is_wired = c.get("is_wired")
    if is_wired is None and agent is not None:
        is_wired = agent["wired"]
    if is_wired:
        rssi = band = None

    levels = []
    if agent:
        levels.append(agent["level"])
    if rssi is not None:
        levels.append(grade(rssi, s["wifi_rssi_warn_dbm"], s["wifi_rssi_crit_dbm"], higher_is_bad=False))
    if not agent:
        if c.get("last_seen") and now - c["last_seen"] <= SAMPLE_FRESH_S:
            levels.append("ok")  # gerade gesehen, keine Auffälligkeit bekannt
        else:
            levels = []  # länger nicht gesehen: kein aktueller Zustand
    level = worst(levels, default="unknown")

    floor = (agent or {}).get("floor") or floors.get(c.get("ap_mac") or "") or floors.get(c.get("switch_mac") or "")
    return {
        "mac": c["mac"], "name": c.get("name") or (agent or {}).get("name"), "ip": c.get("ip"),
        "is_wired": is_wired, "is_agent": agent is not None,
        "ap_mac": c.get("ap_mac"), "ap_name": names.get(c.get("ap_mac") or ""),
        "switch_mac": c.get("switch_mac"), "switch_name": names.get(c.get("switch_mac") or ""),
        "switch_port": c.get("switch_port"), "floor": floor or None,
        "first_seen": c.get("first_seen"), "last_seen": c.get("last_seen"), "is_known": bool(c.get("is_known")),
        "rssi": rssi, "band": band,
        "latency_p95_ms": _p95_recent(agent, now) if agent else None,
        "level": level,
    }


def _agent_only_row(agent: dict, now: float) -> dict:
    return {"mac": AGENT_PREFIX + agent["name"], "name": agent["name"], "ip": None, "is_wired": agent["wired"],
            "ap_mac": None, "switch_mac": None, "switch_port": None, "first_seen": None,
            "last_seen": now - (agent.get("age") or 0), "is_known": True}


def build_clients(now: Optional[float] = None, active_since: Optional[float] = None) -> list[dict]:
    """Alle Endgeräte als ClientSummary-Dicts (auch für topology.py)."""
    now = now or time.time()
    s = settings.get_all(mask_secrets=False)
    agents = _agents(s)
    names = repo_unifi.latest_names()
    floors = repo_unifi.floor_map()
    samples = _latest_samples(now - SAMPLE_FRESH_S)
    used_agents: set[str] = set()
    result = []
    for c in repo_clients.list_all(active_since=active_since):
        agent = agents.get((c.get("name") or "").lower())
        if agent:
            used_agents.add(agent["name"].lower())
        result.append(_summary(c, agent, samples.get(c["mac"]), names, floors, s, now))
    for key, agent in agents.items():
        if key in used_agents:
            continue
        row = _agent_only_row(agent, now)
        if active_since is not None and row["last_seen"] < active_since:
            continue
        result.append(_summary(row, agent, None, names, floors, s, now))
    result.sort(key=lambda x: ((x["name"] or "~").lower(), x["mac"]))
    return result


def _downsample(rows: list[dict], max_points: int = MAX_SAMPLES) -> list[dict]:
    if len(rows) <= max_points:
        return rows
    step = len(rows) / max_points
    return [rows[int(i * step)] for i in range(max_points - 1)] + [rows[-1]]


def _agent_samples(name: str, since_ts: float) -> list[dict]:
    """WLAN-Werte eines Agenten ohne MAC aus den Messungen (je Zeitpunkt einmal)."""
    seen, out = set(), []
    for r in repo_measurements.series(name, None, since_ts):
        if r["ts"] in seen or (r.get("rssi_dbm") is None and not r.get("bssid")):
            continue
        seen.add(r["ts"])
        out.append({"ts": r["ts"], "rssi": r.get("rssi_dbm"), "channel": r.get("wlan_channel"),
                    "band": _band(r.get("band")), "bssid": r.get("bssid"),
                    "tx_rate_mbps": r.get("tx_rate_mbps"), "source": "agent"})
    return out


def roams_from_samples(samples: list[dict], names: dict[str, str],
                       ap_macs: Optional[set] = None) -> list[dict]:
    """Wechsel der BSSID zwischen zwei Messungen = Roaming. BSSID → AP-Name, wo bekannt
    (Geräte-MAC, vap_table oder MAC-Nähe, siehe nc.collectors.ap_names), sonst die BSSID."""
    def label(bssid: Optional[str]) -> Optional[str]:
        return ap_names.label(bssid, names, ap_macs) if bssid else None
    out, last = [], None
    for smp in samples:
        b = (smp.get("bssid") or "").lower() or None
        if b is None:
            continue
        if last is not None and b != last:
            out.append({"ts": smp["ts"], "from_ap": label(last), "to_ap": label(b)})
        last = b
    return out


# --------------------------------------------------------------------------- Endpunkte

@router.get("/api/v2/clients", response_model=ClientListOut)
def list_clients() -> dict:
    return {"items": build_clients()}


@router.get("/api/v2/clients/{mac}", response_model=ClientDetailOut)
def client_detail(mac: str = Path(..., min_length=1, max_length=100),
                  range: Optional[str] = Query(None)) -> dict:  # noqa: A002 - Name aus dem API-Vertrag
    range_ = range or timerange.DEFAULT_RANGE
    since_ts = timerange.since(range_)
    key = mac.strip()
    is_agent_id = key.lower().startswith(AGENT_PREFIX)
    if not is_agent_id:
        key = key.lower()
    summary = next((c for c in build_clients() if c["mac"].lower() == key.lower()), None)
    if summary is None:
        raise HTTPException(status_code=404, detail="Gerät unbekannt.")

    names = {k.lower(): v for k, v in repo_unifi.latest_names().items()}
    if summary["mac"].startswith(AGENT_PREFIX):
        samples = _agent_samples(summary["name"], since_ts)
    else:
        samples = [{**r, "band": _band(r.get("band"))} for r in repo_clients.samples(summary["mac"], since_ts)]
    aps = {d["device_mac"].lower() for d in repo_unifi.latest_devices() if d.get("device_type") == "uap"}
    roams = roams_from_samples(samples, names, aps or None)

    latency = []
    if summary["is_agent"] and summary["name"]:
        # Gleiche Rechnung wie /api/v2/latency/distribution (P3), Ziel „Internet“ zuerst.
        latency = p3_latency.per_target(summary["name"], range_)
        first = _preferred_target([x["target"] for x in latency if x.get("target")])
        latency.sort(key=lambda x: (x.get("target") != first, (x.get("target") or "").lower()))

    events = repo_events.search(since_ts, device_name=summary["name"], limit=100) if summary["name"] else []
    return {
        "client": summary, "range": range_,
        "samples": [{k: smp.get(k) for k in ("ts", "rssi", "channel", "band", "bssid", "tx_rate_mbps", "source")}
                    for smp in _downsample(samples)],
        "latency": latency, "roams": roams[-100:], "events": events,
    }
