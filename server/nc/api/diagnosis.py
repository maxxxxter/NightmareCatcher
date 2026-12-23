"""Endpunkte der Diagnose (Paket P3): Übersicht, Störungen, Marker, Muster, Latenz-Verteilung."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from nc.api.models import (
    IncidentDetailOut,
    IncidentListOut,
    LatencyDistributionOut,
    MarkIn,
    MarkOut,
    OverviewOut,
    PatternsOut,
)
from nc.core import timerange
from nc.core.registry import register_router
from nc.db import repo_incidents
from nc.diagnosis import engine, latency
from nc.diagnosis import patterns as pattern_mod

router = APIRouter(tags=["diagnosis"])
register_router(router)


@router.get("/api/v2/overview", response_model=OverviewOut)
def overview() -> dict:
    return engine.overview()


@router.get("/api/v2/incidents", response_model=IncidentListOut)
def incidents(range: str = "24h", status: Optional[str] = None,  # noqa: A002
              limit: int = Query(200, ge=1, le=1000)) -> dict:
    if status not in (None, "", "open", "closed"):
        raise HTTPException(status_code=422, detail="status muss 'open' oder 'closed' sein")
    rows = repo_incidents.list_range(timerange.since(range), status=status or None, limit=limit)
    counts = repo_incidents.event_counts([r["id"] for r in rows])
    return {"items": [engine.incident_summary(r, counts) for r in rows], "total": len(rows)}


@router.get("/api/v2/incidents/{incident_id}", response_model=IncidentDetailOut)
def incident(incident_id: int) -> dict:
    detail = engine.incident_detail(incident_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Störung unbekannt")
    return detail


@router.post("/api/v2/mark", response_model=MarkOut)
def mark(payload: Optional[MarkIn] = None) -> dict:
    payload = payload or MarkIn()
    return engine.mark(payload.note, payload.device_name)


@router.get("/api/v2/patterns", response_model=PatternsOut)
def patterns(range: str = "7d") -> dict:  # noqa: A002
    timerange.seconds(range)
    return pattern_mod.patterns(range)


@router.get("/api/v2/latency/distribution", response_model=LatencyDistributionOut)
def latency_distribution(device: str = Query(..., min_length=1, max_length=80),
                         target: Optional[str] = Query(None, max_length=80),
                         range: str = "24h") -> dict:  # noqa: A002
    timerange.seconds(range)
    return latency.distribution(device, target, range)
