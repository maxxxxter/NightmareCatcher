"""Lesende Endpunkte der Basis: Status, Ereignisse, Gesundheit, Verlauf, Meta.

Die v1-Pfade bleiben erhalten, bis die neue Oberfläche (P6-P8) sie ablöst.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Body
from ncommon.categories import AREAS, CATEGORIES, CATEGORY_TOGGLE, SEVERITY_LABELS, SOURCES
from ncommon.floors import FLOOR_LABELS
from ncommon.version import APP_VERSION, version_tuple

from nc.api.models import (CategoriesOut, EventWithRelatedOut, HealthSummaryOut, HeatmapOut, UnifiDeviceOut,
                           VersionOut)
from nc.collectors.ping import check_targets
from nc.core import state
from nc.core.events import emit
from nc.core.grading import LEVEL_ORDER, grade
from nc.core.registry import register_router
from nc.db import repo_events, repo_measurements, repo_ping, repo_speedtest, repo_unifi
from nc.settings import store as settings

router = APIRouter(tags=["dashboard"])
register_router(router)


def _agent_status(s: dict) -> list[dict]:
    return repo_measurements.device_status(
        stale_after_seconds=s["stale_after_seconds"],
        loss_warn=s["loss_percent_warn"], loss_crit=s["loss_percent_crit"],
        jitter_warn=s["jitter_ms_warn"], jitter_crit=s["jitter_ms_crit"],
    )


@router.get("/api/ping")
def ping() -> dict:
    return {"status": "ok", "ts": time.time()}


@router.get("/api/status")
def status() -> list[dict]:
    return _agent_status(settings.get_all(mask_secrets=False))


@router.get("/api/events", response_model=list[EventWithRelatedOut])
def events(limit: int = 100) -> list[dict]:
    limit = max(1, min(limit, 1000))
    return repo_events.with_correlation(limit=limit, window_seconds=settings.get("correlation_window_seconds"))


@router.get("/api/unifi/devices", response_model=list[UnifiDeviceOut])
@router.get("/api/v2/unifi/devices", response_model=list[UnifiDeviceOut])
def unifi_devices() -> list[dict]:
    return repo_unifi.latest_devices()


@router.get("/api/gateway/health")
def gateway_health() -> dict:
    if not state.gateway_health:
        return {"available": False}
    return {"available": True, **state.gateway_health}


def compute_health_summary() -> dict:
    """Schlechtester Zustand über alle überwachten Bereiche (Live-Werte + Ereignisse der letzten 15 min)."""
    s = settings.get_all(mask_secrets=False)
    now = time.time()
    worst = "ok"
    reasons: list[str] = []

    def bump(level: str, reason: str) -> None:
        nonlocal worst
        if level not in ("warning", "critical"):
            return
        reasons.append(reason)
        if LEVEL_ORDER[level] > LEVEL_ORDER[worst]:
            worst = level

    agents = _agent_status(s)
    if s["monitor_agents"]:
        for d in agents:
            bump(d["level"], f"{d['device_name']}: {d['target_label']} auffällig")

    for t in check_targets(s):
        if not s[t["monitor_key"]]:
            continue
        buf = state.ping_samples.get(t["label"])
        last = buf.last() if buf else None
        if last is None:
            continue
        kind = "Dienst-Check" if t["kind"] == "tcp" else "Dauerping"
        if last["rtt"] is None:
            bump("critical", f"{kind} {t['label']}: keine Antwort")
        else:
            bump(grade(last["rtt"], t["warn"], t["crit"]), f"{kind} {t['label']}: {last['rtt']:.0f} ms")

    levels = state.gateway_health.get("levels", {})
    if s["monitor_gateway"]:
        for key, label in (("cpu", "Router-CPU"), ("mem", "Router-Speicher"), ("temp", "Router-Temperatur")):
            bump(levels.get(key, "ok"), f"{label} erhöht")
    if s["monitor_wan"]:
        if levels.get("wan_latency") in ("warning", "critical"):
            bump(levels["wan_latency"], "Internet-Latenz am Gateway erhöht")
        wan_status = state.gateway_health.get("wan_status")
        if wan_status and wan_status not in ("ok", "unknown"):
            bump("critical", f"WAN-Status: {wan_status}")

    devices = repo_unifi.latest_devices()
    if s["monitor_ports"]:
        for d in devices:
            if d["state"] is not None and d["state"] != 1 and now - d["ts"] < 300:
                bump("critical", f"UniFi-Gerät offline: {d['device_name']}")

    for e in repo_events.since(now - 900):
        toggle = CATEGORY_TOGGLE.get(e["category"])
        if toggle and not s.get(toggle, True):
            continue
        bump(e["severity"], e["message"][:90])

    seen: set[str] = set()
    unique = [r for r in reasons if not (r in seen or seen.add(r))]
    has_data = bool(agents) or bool(state.gateway_health) or bool(devices) or any(
        bool(b) for b in state.ping_samples.values())
    return {"level": worst if has_data else "unknown", "reasons": unique[:6], "ts": now}


@router.get("/api/health-summary", response_model=HealthSummaryOut)
def health_summary() -> dict:
    return compute_health_summary()


@router.get("/api/server-pings")
def server_pings() -> list[dict]:
    s = settings.get_all(mask_secrets=False)
    result = []
    for t in check_targets(s):
        buf = state.ping_samples.get(t["label"])
        samples = buf.items() if buf else []
        rtts = [x["rtt"] for x in samples if x["rtt"] is not None]
        losses = sum(1 for x in samples if x["rtt"] is None)
        current = samples[-1]["rtt"] if samples else None
        level = "critical" if (samples and current is None) else grade(current, t["warn"], t["crit"])
        result.append({
            "label": t["label"], "ip": f"{t['host']}:{t['port']}" if t["port"] else t["host"],
            "samples": samples,
            "current_ms": round(current, 1) if current is not None else None,
            "avg_ms": round(sum(rtts) / len(rtts), 1) if rtts else None,
            "max_ms": round(max(rtts), 1) if rtts else None,
            "loss_percent": round(losses / len(samples) * 100, 1) if samples else None,
            "level": level, "warn_ms": t["warn"], "crit_ms": t["crit"],
        })
    return result


@router.get("/api/history")
def history(minutes: int = 1440) -> dict:
    s = settings.get_all(mask_secrets=False)
    minutes = max(1, min(minutes, 30 * 1440))
    since_ts = time.time() - minutes * 60
    return {"minutes": minutes,
            "targets": {t["label"]: repo_ping.history(t["label"], since_ts) for t in check_targets(s)}}


@router.get("/api/speedtest")
def speedtest_results(days: int = 7) -> dict:
    """Nur noch Altdaten (Speedtest liegt ab 2.0 beim Speed-Monitor)."""
    return {"results": repo_speedtest.history(time.time() - days * 86400), "removed": True,
            "wan_max_mbps": None, "interval_hours": 0}


@router.get("/api/unifi/throughput")
def throughput_removed() -> dict:
    """Speedmeter entfernt (liegt beim Speed-Monitor). Bleibt als leere Antwort, bis die alte Oberfläche weg ist."""
    return {"down_mbps": None, "up_mbps": None, "ts": None, "wan_max_mbps": None, "removed": True}


def heatmap_cells(days: int) -> dict:
    since_ts = time.time() - days * 86400
    cells = [[0] * 24 for _ in range(7)]
    total = 0
    for e in repo_events.since(since_ts):
        if e["severity"] not in ("warning", "critical"):
            continue
        lt = time.localtime(e["ts"])
        cells[lt.tm_wday][lt.tm_hour] += 1
        total += 1
    return {"days": days, "cells": cells, "total": total, "max": max((v for row in cells for v in row), default=0)}


@router.get("/api/heatmap", response_model=HeatmapOut)
def heatmap(days: int = 30) -> dict:
    return heatmap_cells(max(1, min(days, 90)))


@router.post("/api/mark")
def mark_moment(payload: dict = Body(default={})) -> dict:
    """v1-Marker ('Jetzt ruckelt es!'). Der 2.0-Marker mit Analyse ist POST /api/v2/mark (P3)."""
    note = str(payload.get("note", "")).strip()[:200]
    now = time.time()
    msg = "Manueller Marker gesetzt (Störung bemerkt)" + (f": {note}" if note else "")
    event_id = emit("user", "info", "user_marker", msg, device_name="Nutzer", ts=now)
    window = settings.get("correlation_window_seconds")
    context = [e for e in repo_events.since(now - window) if e["category"] != "user_marker"]
    return {"status": "ok", "ts": now, "event_id": event_id, "context_count": len(context)}


@router.get("/api/floors")
@router.get("/api/v2/meta/floors")
def floors() -> list[str]:
    return FLOOR_LABELS


@router.get("/api/version", response_model=VersionOut)
def version_info() -> VersionOut:
    latest = state.latest_release.get("tag")
    return VersionOut(current=APP_VERSION, latest=latest,
                      update_available=bool(latest) and version_tuple(latest) > version_tuple(APP_VERSION),
                      release_url=state.latest_release.get("url"))


@router.get("/api/v2/meta/categories", response_model=CategoriesOut)
def categories() -> dict:
    return {"categories": CATEGORIES, "severities": SEVERITY_LABELS, "areas": AREAS, "sources": SOURCES}


@router.get("/api/v2/events", response_model=list[EventWithRelatedOut])
def events_v2(range: str = "24h", severity: str = "", category: str = "",  # noqa: A002
              device: str = "", floor: str = "", limit: int = 500) -> list[dict]:
    """Gefilterte Ereignisliste (severity/category kommagetrennt), neueste zuerst."""
    from nc.core.timerange import since
    return repo_events.search(
        since(range), severity=[x for x in severity.split(",") if x] or None,
        category=[x for x in category.split(",") if x] or None, device_name=device or None,
        floor=floor or None, limit=max(1, min(limit, 2000)))
