"""Netzplan (P7): GET /api/v2/topology.

Flache Knotenliste mit ``parent`` (Gateway → Switches → APs → Clients). Quellen:
unifi_devices (Infrastruktur), topology_links (wer hängt an wem, füllt P2),
lan_throughput (Auslastung des Uplinks, färbt die Linien), clients/measurements
(Endgeräte und Agenten, über clients.build_clients).
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter

from nc.api.clients import build_clients
from nc.api.models import TopologyOut
from nc.core import state
from nc.core.grading import grade, worst
from nc.core.registry import register_router
from nc.db import repo_lan_throughput, repo_topology, repo_unifi
from nc.settings import store as settings

router = APIRouter(tags=["topology"])
register_router(router)

TYPE_MAP = {"ugw": "gateway", "udm": "gateway", "uxg": "gateway", "usw": "switch", "uap": "ap"}
#: Endgeräte, die länger nicht gesehen wurden, erscheinen nicht im Netzplan.
CLIENT_ACTIVE_S = 3600
#: Zufriedenheit eines APs (UniFi „satisfaction“) unter diesem Wert → Warnung.
AP_SATISFACTION_WARN = 60
#: Kennzahlen je Gerät in ``detail`` (siehe docs/api-v2.md, Topologie).
STAT_KEYS = ("channel_util_pct", "ports_up", "ports_total", "cpu", "mem")


def _device_level(dev: dict, util: Optional[float], s: dict) -> str:
    if dev.get("state") is not None and dev["state"] != 1:
        return "critical"
    levels = ["ok"]
    if util is not None:
        levels.append(grade(util, s["lan_util_warn_pct"], s["lan_util_crit_pct"]))
    sat = dev.get("satisfaction")
    if dev.get("device_type") == "uap" and sat is not None and sat < AP_SATISFACTION_WARN:
        levels.append("warning")
    return worst(levels)


def build_topology(now: Optional[float] = None, include_clients: bool = True) -> dict:
    now = now or time.time()
    s = settings.get_all(mask_secrets=False)
    devices = repo_unifi.latest_devices()
    links = {r["child_mac"].lower(): r for r in repo_topology.all_links() if r.get("child_mac")}
    uplinks = {r["device_mac"].lower(): r for r in repo_lan_throughput.latest(uplinks_only=True)}
    live = repo_unifi.live_stats()
    gw = state.gateway_health

    nodes: list[dict] = []
    ids: set[str] = set()
    gateways = []
    for dev in devices:
        mac = dev["device_mac"].lower()
        ntype = TYPE_MAP.get((dev.get("device_type") or "").lower(), "unknown")
        up = uplinks.get(mac)
        util = repo_lan_throughput.utilization_pct(up["rx_bps"], up["tx_bps"], up["link_mbps"]) if up else None
        link = links.get(mac)
        detail = {k: dev.get(k) for k in ("model", "ip", "num_sta", "satisfaction", "uptime", "device_type")
                  if dev.get(k) is not None}
        # Kennzahlen für die Seitenleiste im Netz: immer vorhanden, ohne Quelle null.
        stats = dict.fromkeys(STAT_KEYS)
        stats.update({k: v for k, v in (live.get(mac) or {}).items() if k in STAT_KEYS})
        if ntype == "gateway" and str(gw.get("mac") or "").lower() == mac:
            for k in ("cpu", "mem"):
                if stats[k] is None and gw.get(k) is not None:
                    stats[k] = gw[k]
        detail.update(stats)
        if up:
            detail.update({"uplink_rx_bps": up["rx_bps"], "uplink_tx_bps": up["tx_bps"],
                           "uplink_link_mbps": up["link_mbps"]})
        node = {
            "id": mac, "name": dev.get("device_name") or mac, "type": ntype,
            "parent": ((link.get("parent_mac") or "").lower() or None) if link else None,
            "port": link.get("port") if link else None,
            "floor": dev.get("floor"), "level": _device_level(dev, util, s),
            "utilization_pct": util, "detail": detail,
        }
        nodes.append(node)
        ids.add(mac)
        if ntype == "gateway":
            gateways.append(mac)

    # Geräte ohne bekannten Uplink hängen am (einzigen) Gateway; markiert als geschätzt.
    root = gateways[0] if len(gateways) == 1 else None
    for node in nodes:
        if node["parent"] and node["parent"] not in ids:
            node["detail"]["parent_mac_unknown"] = node["parent"]
            node["parent"] = None
        if node["parent"] is None and node["type"] != "gateway" and root:
            node["parent"] = root
            node["detail"]["parent_guessed"] = True

    if include_clients:
        for c in build_clients(now=now, active_since=now - CLIENT_ACTIVE_S):
            cid = c["mac"].lower() if not c["mac"].startswith("agent:") else c["mac"]
            if cid in ids:
                continue
            link = links.get(cid)
            parent = (c.get("ap_mac") or c.get("switch_mac") or (link or {}).get("parent_mac") or "").lower() or None
            port = c.get("switch_port") if c.get("switch_port") is not None else (link or {}).get("port")
            if parent not in ids:
                parent = None
            nodes.append({
                "id": cid, "name": c.get("name") or c["mac"], "type": "agent" if c["is_agent"] else "client",
                "parent": parent, "port": port if parent else None, "floor": c.get("floor"),
                "level": c["level"], "utilization_pct": None,
                "detail": {k: c.get(k) for k in ("ip", "is_wired", "rssi", "band", "is_known", "latency_p95_ms")},
            })
            ids.add(cid)
    return {"ts": now, "nodes": nodes}


@router.get("/api/v2/topology", response_model=TopologyOut)
def topology() -> dict:
    return build_topology()
