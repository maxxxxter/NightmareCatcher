"""Messung an diesem PC (P12): ``GET /api/v2/local/status``.

Zeigt, was der Messkern im Server-Prozess gerade misst (Ziele, letzte Werte,
WLAN, Traceroute, Protokoll). Gespeicherte Messwerte stehen wie bei jedem Agenten
in den übrigen Endpunkten unter dem Gerätenamen dieses PCs.
"""
from __future__ import annotations

from fastapi import APIRouter

from nc.api.models import LocalStatusOut
from nc.collectors import local_measure
from nc.core.registry import register_router

router = APIRouter(tags=["local"])
register_router(router)


@router.get("/api/v2/local/status", response_model=LocalStatusOut)
def local_status() -> dict:
    return local_measure.status()
