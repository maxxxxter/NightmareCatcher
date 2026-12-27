"""Empfang von Agent-Daten: Messungen, Ereignisse, Traceroutes, Befehlskanal.

Alle Endpunkte hier sind durch das optionale Agent-Token geschützt
(core.auth.require_agent). Ohne gesetztes Token bleiben sie offen.
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from nc.api.models import (AgentCommand, AgentCommandCreateIn, AgentCommandCreateOut, AgentCommandResultIn,
                           AgentCommandsOut, ReportIn, ReportOut, StatusOut, TracerouteCreatedOut, TracerouteIn,
                           TracerouteOut)
from nc.core import capabilities
from nc.core.auth import require_admin, require_agent
from nc.core.events import emit
from nc.core.registry import register_router
from nc.core.timerange import since
from nc.db import repo_agent_commands, repo_clients, repo_measurements, repo_traceroutes
from nc.settings import store as settings

router = APIRouter(tags=["ingest"])
register_router(router)

# Höchstens so viele offene Aufträge je Gerät (sonst 429).
MAX_OPEN_COMMANDS = 20

# Zeitstempel weit in der Zukunft (falsche Uhr am Agent-PC) werden auf "jetzt" gesetzt.
MAX_FUTURE_SKEW = 300


def _ts(ts: Optional[float]) -> float:
    now = time.time()
    if ts is None or ts > now + MAX_FUTURE_SKEW or ts <= 0:
        return now
    return ts


def _commands_out(rows: list[dict]) -> list[AgentCommand]:
    return [AgentCommand(id=r["id"], kind=r["kind"], payload=r["payload"], created_ts=r["created_ts"]) for r in rows]


def store_report(payload: ReportIn, pick_commands: bool = True) -> list[dict]:
    """Speichert einen Report (Agent per HTTP oder Messung im Server-Prozess) und
    liefert die offenen Aufträge für dieses Gerät (werden dabei als abgeholt markiert).
    ``pick_commands=False``: Aufträge holt der Aufrufer selbst ab."""
    ts = _ts(payload.ts)
    for m in payload.measurements:
        received = min(m.received, m.sent)
        loss = 0.0 if m.sent == 0 else (1 - received / m.sent) * 100
        repo_measurements.insert(
            ts, payload.device_name, payload.floor, m.target_label, m.target_ip, m.sent, received, loss,
            m.avg_latency_ms, m.jitter_ms, payload.connection_type, payload.wlan_signal_percent,
            payload.wlan_channel, payload.rssi_dbm, payload.band, payload.bssid, payload.tx_rate_mbps,
        )
    if payload.mac:
        mac = payload.mac.lower()
        repo_clients.upsert(mac, ts, name=payload.device_name,
                            is_wired=(payload.connection_type or "").lower() in ("lan", "ethernet", "kabel"))
        if payload.rssi_dbm is not None or payload.bssid:
            repo_clients.insert_sample(mac, "agent", ts=ts, rssi=payload.rssi_dbm, channel=payload.wlan_channel,
                                       band=payload.band, bssid=payload.bssid, tx_rate_mbps=payload.tx_rate_mbps)
    if settings.get("monitor_agents"):
        for e in payload.events:
            emit("agent", e.severity, e.category, e.message, device_name=payload.device_name,
                 floor=payload.floor, detail=e.detail, ts=ts)
    return repo_agent_commands.pick_pending(payload.device_name) if pick_commands else []


def _is_own_pc(device_id: Optional[str], ts: Optional[float]) -> bool:
    """True, wenn der Server diesen PC selbst misst (gleiche feste Geräte-ID) und den
    Zeitpunkt ``ts`` schon abdeckt (nachgelieferte Meldungen aus einem Ausfall zählen)."""
    if not device_id:
        return False
    from nc.collectors import local_measure  # spät: Collector-Modul hängt an diesem Modul
    return local_measure.owns_device(device_id, _ts(ts))


@router.post("/api/report", response_model=ReportOut, dependencies=[Depends(require_agent)])
def report(payload: ReportIn) -> ReportOut:
    if _is_own_pc(payload.device_id, payload.ts):
        # Separater Agent auf dem Server-PC: die Messung im Server-Prozess gilt, sonst
        # stünde derselbe PC doppelt in Statistik und Diagnose. Aufträge an den Namen des
        # Agenten (z. B. Marker im Agent-Fenster) arbeitet ab jetzt sie ab.
        from nc.collectors import local_measure
        local_measure.register_alias(payload.device_name)
        return ReportOut(status="duplicate", commands=[])
    return ReportOut(status="ok", commands=_commands_out(store_report(payload)))


@router.get("/api/v2/agent/commands", response_model=AgentCommandsOut, dependencies=[Depends(require_agent)])
def agent_commands(device: str = Query(..., min_length=1, max_length=80)) -> AgentCommandsOut:
    """Agent holt offene Aufträge ab (werden dabei als abgeholt markiert)."""
    return AgentCommandsOut(commands=_commands_out(repo_agent_commands.pick_pending(device)))


@router.post("/api/v2/agent/commands/{command_id}/result", response_model=StatusOut,
             dependencies=[Depends(require_agent)])
def agent_command_result(command_id: int, payload: AgentCommandResultIn) -> StatusOut:
    if not repo_agent_commands.complete(command_id, payload.device_name, payload.result):
        raise HTTPException(status_code=404, detail="Auftrag unbekannt oder schon erledigt.")
    return StatusOut()


@router.post("/api/v2/agent/commands", response_model=AgentCommandCreateOut,
             dependencies=[Depends(require_admin), Depends(capabilities.require("agents"))])
def create_agent_command(payload: AgentCommandCreateIn) -> AgentCommandCreateOut:
    """Auftrag an einen Agenten von Hand (Admin). Der Marker legt seine Aufträge serverseitig
    an (diagnosis.engine), nicht über diesen Endpunkt. Payload je Art geprüft (models)."""
    if repo_agent_commands.count_open(payload.device_name) >= MAX_OPEN_COMMANDS:
        raise HTTPException(status_code=429, headers={"Retry-After": "60"},
                            detail=f"Schon {MAX_OPEN_COMMANDS} offene Aufträge für dieses Gerät.")
    return AgentCommandCreateOut(id=repo_agent_commands.create(payload.device_name, payload.kind, payload.payload))


def store_traceroute(payload: TracerouteIn) -> int:
    """Speichert eine Traceroute (Agent per HTTP oder Messung im Server-Prozess)."""
    ts = _ts(payload.ts)
    hops = [h.model_dump() for h in payload.hops]
    tr_id = repo_traceroutes.insert(payload.device_name, payload.target, payload.trigger, hops, ts=ts)
    if payload.command_id is not None:
        repo_agent_commands.complete(payload.command_id, payload.device_name, {"traceroute_id": tr_id})
    last = next((h for h in reversed(payload.hops) if h.ip), None)
    timeouts = sum(1 for h in payload.hops if h.rtt_ms and all(r is None for r in h.rtt_ms))
    emit("agent", "info", "traceroute",
         f"Traceroute von '{payload.device_name}' nach {payload.target}: {len(payload.hops)} Hops"
         + (f", {timeouts} ohne Antwort" if timeouts else "")
         + (f", zuletzt {last.ip}" if last else ""),
         device_name=payload.device_name, detail={"traceroute_id": tr_id, "trigger": payload.trigger}, ts=ts)
    return tr_id


@router.post("/api/v2/traceroute", response_model=TracerouteCreatedOut, dependencies=[Depends(require_agent)])
def traceroute(payload: TracerouteIn) -> TracerouteCreatedOut:
    if payload.command_id is None and _is_own_pc(payload.device_id, payload.ts):
        # Auffälligkeits-Traceroute eines separaten Agenten auf dem Server-PC: die Messung
        # im Server-Prozess verfolgt dieselben Ziele schon selbst. Angenommen, nicht gespeichert.
        return TracerouteCreatedOut(id=0)
    return TracerouteCreatedOut(id=store_traceroute(payload))


@router.get("/api/v2/traceroutes", response_model=list[TracerouteOut])
def traceroutes(range: str = "24h", device: Optional[str] = None) -> list[dict]:  # noqa: A002
    return repo_traceroutes.between(since(range), device_name=device)
