"""Interner Durchsatz für die Tachos (P2): ``GET /api/v2/lan/throughput`` und
``GET /api/v2/lan/throughput/{device_mac}``.

Raten in Bit/s. Auslastung über ``repo_lan_throughput.utilization_pct``, Ampel nach
``lan_util_warn_pct`` / ``lan_util_crit_pct``. Ist der letzte Wert eines Ports älter
als ``stale_after()``, bleiben bei Uplinks die Werte stehen, die Ampel ist aber
``unknown``; veraltete Ports (nicht mehr aktiv) fallen weg.

Sortierung: Geräte nach Name, darin zuerst der Uplink, dann die Ports aufsteigend.
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from nc.api.models import LanThroughputItem, LanThroughputOut, Range
from nc.collectors import lan_throughput as collector
from nc.core import timerange
from nc.core.grading import grade
from nc.core.registry import register_router
from nc.db import repo_lan_throughput, repo_unifi
from nc.settings import store as settings

router = APIRouter(tags=["lan"])
register_router(router)

TYPE_MAP = {"udm": "ugw", "uxg": "ugw", "ugw": "ugw", "usw": "usw", "uap": "uap"}


def stale_after(s: dict) -> float:
    return max(120.0, 4.0 * float(s.get("unifi_poll_interval_seconds") or 30))


def _items(rows: list[dict], range_: str, s: dict, now: float) -> list[LanThroughputItem]:
    devices = {d["device_mac"]: d for d in repo_unifi.latest_devices()}
    since = timerange.since(range_, now)
    warn, crit = s["lan_util_warn_pct"], s["lan_util_crit_pct"]
    limit = stale_after(s)
    items = []
    for r in rows:
        mac, idx = r["device_mac"], r["port_idx"]
        if idx is not None and now - r["ts"] > limit:
            continue                       # Port nicht mehr aktiv (getrennt oder Gerät weg)
        dev = devices.get(mac, {})
        meta = collector.port_meta.get((mac, idx), {})
        util = repo_lan_throughput.utilization_pct(r["rx_bps"], r["tx_bps"], r["link_mbps"])
        level = grade(util, warn, crit) if now - r["ts"] <= limit else "unknown"
        items.append(LanThroughputItem(
            device_mac=mac, device_name=dev.get("device_name"),
            device_type=TYPE_MAP.get(dev.get("device_type") or "", dev.get("device_type")),
            floor=dev.get("floor"), port_idx=idx,
            port_name=meta.get("port_name") or ("Uplink" if idx is None else f"Port {idx}"),
            is_uplink=idx is None or bool(meta.get("is_uplink")),
            link_mbps=r["link_mbps"], rx_bps=r["rx_bps"], tx_bps=r["tx_bps"],
            utilization_pct=util, level=level,
            history=repo_lan_throughput.query_range(mac, idx, since, now, max_points=120),
        ))
    items.sort(key=lambda i: ((i.device_name or i.device_mac).lower(), i.device_mac,
                              -1 if i.port_idx is None else i.port_idx))
    return items


def _source(rows: list[dict]) -> str:
    if not rows:
        return "none"
    src = collector.status.get("source")
    return src if src in ("legacy", "integration") else "legacy"


@router.get("/api/v2/lan/throughput", response_model=LanThroughputOut)
def lan_throughput(range: Optional[Range] = Query(default=None),  # noqa: A002 - Name aus dem Vertrag
                   scope: str = Query(default="uplinks", pattern="^(uplinks|all)$")) -> LanThroughputOut:
    s = settings.get_all(mask_secrets=False)
    now = time.time()
    rows = repo_lan_throughput.latest(uplinks_only=(scope == "uplinks"))
    return LanThroughputOut(ts=now, source=_source(rows), items=_items(rows, range or timerange.DEFAULT_RANGE, s, now))


@router.get("/api/v2/lan/throughput/{device_mac}", response_model=LanThroughputOut)
def lan_throughput_device(device_mac: str, range: Optional[Range] = Query(default=None)) -> LanThroughputOut:  # noqa: A002
    s = settings.get_all(mask_secrets=False)
    now = time.time()
    mac = device_mac.lower()
    rows = repo_lan_throughput.latest(device_mac=mac)
    if not rows and mac not in {d["device_mac"] for d in repo_unifi.latest_devices()}:
        raise HTTPException(status_code=404, detail=f"Unbekanntes Gerät '{device_mac}'")
    return LanThroughputOut(ts=now, source=_source(rows), items=_items(rows, range or timerange.DEFAULT_RANGE, s, now))
