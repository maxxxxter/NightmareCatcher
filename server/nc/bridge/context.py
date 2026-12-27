"""Aktueller Internet-Kontext mit Rückfall.

Reihenfolge der Quellen in ``wan_context``:
1. ``speed_monitor`` (Prometheus-Abruf), wenn jünger als 3 Abruf-Intervalle
   (mindestens 120 s),
2. ``unifi_gateway`` (eigene WAN-Grundabfrage am Gateway, schreibt der
   UniFi-Collector), wenn jünger als 10 min.

Ein Webhook-Eintrag (``source="webhook"``) überschreibt nur den WAN-Status
(``up``), wenn er neuer ist als der gewählte Eintrag: Ausfälle meldet der
Speed-Monitor per Webhook sofort, der Abruf kommt erst im nächsten Takt.

Für die Diagnose (P3) und die Oberfläche: ``current()``.
"""
from __future__ import annotations

import time
from typing import Optional

from nc.db import repo_wan_context
from nc.settings import store as settings

GATEWAY_MAX_AGE_S = 600


def speed_monitor_max_age() -> float:
    return max(120.0, 3.0 * float(settings.get("bridge_poll_seconds") or 30))


def current(now: Optional[float] = None) -> Optional[dict]:
    """Bester verfügbarer Eintrag oder None. Ergebnis wie eine wan_context-Zeile plus
    ``age_s`` und ``up_source`` (woher der WAN-Status stammt)."""
    now = now or time.time()
    chosen = None
    sm = repo_wan_context.latest("speed_monitor", live_only=True)
    if sm and now - sm["ts"] <= speed_monitor_max_age():
        chosen = dict(sm)
    else:
        gw = repo_wan_context.latest("unifi_gateway", live_only=True)
        if gw and now - gw["ts"] <= GATEWAY_MAX_AGE_S:
            chosen = dict(gw)
    wh = repo_wan_context.latest("webhook", live_only=True)
    if chosen is None:
        if wh and wh["up"] is not None and now - wh["ts"] <= GATEWAY_MAX_AGE_S:
            chosen = dict(wh)
        else:
            return None
    chosen["up_source"] = chosen["source"]
    if wh and wh["up"] is not None and wh["ts"] > chosen["ts"]:
        chosen["up"] = wh["up"]
        chosen["up_source"] = "webhook"
    chosen["age_s"] = round(now - chosen["ts"], 1)
    return chosen
