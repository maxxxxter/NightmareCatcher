"""Kopplung von Agenten (Konzept 2.1 Regel 3, Paket P13).

Endpunkte (Vertrag in docs/api-v2.md, Abschnitt „Kopplung“):

Am Server (Admin, nur mit Server-Modul):
    GET    /api/v2/admin/pairing                 offener Code, gekoppelte Agenten, Adressen, mDNS
    POST   /api/v2/admin/pairing/code            neuen 6-stelligen Code erzeugen (10 min gültig)
    DELETE /api/v2/admin/pairing/code            offenen Code verwerfen
    DELETE /api/v2/admin/pairing/agents/{id}     gekoppelten Agenten entfernen (Token ungültig)

Für den Agenten (ohne Anmeldung, nur mit Server-Modul):
    GET    /api/v2/pairing/info                  „Bin ich ein NightmareCatcher-Server?“
    POST   /api/v2/pairing/claim                 Code einlösen -> eigenes Agent-Token + Vorgaben

Für gekoppelte Agenten (Agent-Token):
    GET    /api/v2/agent/config                  Takt, Ziele, Schwellen (Agent wertet nicht selbst aus)
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ncommon.hosts import is_valid_target
from ncommon.version import APP_VERSION

from nc.core import auth, capabilities, pairing
from nc.core.auth import require_admin, require_agent
from nc.core.events import emit
from nc.core.registry import register_router
from nc.settings import store as settings

router = APIRouter(tags=["pairing"])
register_router(router)

APP_ID = "NightmareCatcher"
PAIRING_API = 1


# --- Modelle (eigene Datei statt models.py, damit Pakete nicht kollidieren) -----------

class PairedAgentOut(BaseModel):
    id: str
    device_name: str
    device_id: Optional[str] = None
    floor: Optional[str] = None
    paired_at: Optional[float] = None
    last_seen: Optional[float] = None
    agent_version: Optional[str] = None


class PairingCodeOut(BaseModel):
    code: Optional[str] = None
    expires_at: Optional[float] = None
    ttl_seconds: int = 0


class MdnsStatusOut(BaseModel):
    enabled: bool = False
    active: bool = False
    available: bool = True
    detail: Optional[str] = None


class PairingStateOut(BaseModel):
    server_name: str
    stage: str
    pairing: PairingCodeOut
    agents: list[PairedAgentOut]
    urls: list[str]
    mdns: MdnsStatusOut
    shared_token_set: bool
    open_without_token: bool


class PairingInfoOut(BaseModel):
    app: str = APP_ID
    version: str
    server_name: str
    pairing_api: int = PAIRING_API
    pairing_open: bool


class AgentConfigOut(BaseModel):
    report_interval_seconds: int
    ping_count: int
    gateway: str
    internet: list[str]
    loss_percent_trigger: float
    jitter_ms_trigger: float
    traceroute_on_anomaly: bool


class ClaimIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
    device_name: str = Field(..., min_length=1, max_length=80)
    device_id: Optional[str] = Field(None, max_length=80)
    floor: Optional[str] = Field(None, max_length=20)
    agent_version: Optional[str] = Field(None, max_length=40)


class ClaimOut(BaseModel):
    agent_id: str
    agent_token: str
    server_name: str
    version: str
    config: AgentConfigOut


class StatusOut(BaseModel):
    success: bool
    message: str = ""


# --- Vorgaben für Agenten ----------------------------------------------------------

def agent_config() -> dict:
    """Takt, Ziele und Schwellen für gekoppelte Agenten (dieselben Quellen wie die
    Messung im Server-Prozess, P12: Dauerping-Ziele, Agenten-Schwellen)."""
    s = settings.get_all(mask_secrets=True)
    internet: list[str] = []
    for host in (s.get("ping_target_internet"), s.get("local_internet_extra")):
        host = str(host or "").strip()
        if host and is_valid_target(host) and host not in internet:
            internet.append(host)
    return {
        "report_interval_seconds": int(s["agent_report_interval_seconds"]),
        "ping_count": int(s["agent_ping_count"]),
        "gateway": str(s["ping_target_local"]).strip(),
        "internet": internet,
        "loss_percent_trigger": float(s["loss_percent_warn"]),
        "jitter_ms_trigger": float(s["jitter_ms_warn"]),
        "traceroute_on_anomaly": bool(s["traceroute_auto"]),
    }


def _mdns_status() -> dict:
    try:
        from nc.collectors import mdns
        return mdns.status()
    except Exception as e:  # noqa: BLE001
        return {"enabled": False, "active": False, "available": False, "detail": str(e)}


def _state() -> dict:
    return {
        "server_name": pairing.server_name(),
        "stage": capabilities.stage(),
        "pairing": pairing.code_info(),
        "agents": pairing.list_agents(),
        "urls": pairing.server_urls(capabilities.current_bind()),
        "mdns": _mdns_status(),
        "shared_token_set": bool(settings.get("agent_token")),
        "open_without_token": not settings.get("agent_token") and not pairing.has_agents(),
    }


# --- Admin ---------------------------------------------------------------------------

@router.get("/api/v2/admin/pairing", response_model=PairingStateOut, dependencies=[Depends(require_admin)])
def pairing_state() -> dict:
    return _state()


@router.post("/api/v2/admin/pairing/code", response_model=PairingStateOut,
             dependencies=[Depends(require_admin), Depends(capabilities.require("agents"))])
def create_code() -> dict:
    pairing.new_code()
    return _state()


@router.delete("/api/v2/admin/pairing/code", response_model=PairingStateOut, dependencies=[Depends(require_admin)])
def cancel_code() -> dict:
    pairing.cancel_code()
    return _state()


@router.delete("/api/v2/admin/pairing/agents/{agent_id}", response_model=StatusOut,
               dependencies=[Depends(require_admin)])
def remove_agent(agent_id: str) -> StatusOut:
    if not pairing.remove(agent_id):
        raise HTTPException(status_code=404, detail="Agent nicht gefunden")
    return StatusOut(success=True, message="Agent entfernt. Sein Token gilt nicht mehr.")


# --- Agent: finden und koppeln ------------------------------------------------------

@router.get("/api/v2/pairing/info", response_model=PairingInfoOut,
            dependencies=[Depends(capabilities.require("agents"))])
def pairing_info() -> PairingInfoOut:
    return PairingInfoOut(version=APP_VERSION, server_name=pairing.server_name(),
                          pairing_open=pairing.pairing_open())


@router.post("/api/v2/pairing/claim", response_model=ClaimOut,
             dependencies=[Depends(capabilities.require("agents"))])
def pairing_claim(payload: ClaimIn, request: Request) -> ClaimOut:
    key = f"pair:{auth.client_host(request)}"
    auth._check_rate_limit(key, "Kopplungscodes")
    try:
        agent, token = pairing.claim(payload.code, payload.device_name, payload.device_id,
                                     payload.floor, payload.agent_version)
    except pairing.PairingError as e:
        if e.reason in ("invalid", "exhausted"):
            auth._record_failure(key)
        status = 410 if e.reason in ("expired", "none", "exhausted") else 401
        raise HTTPException(status_code=status, detail={"code": f"pairing_{e.reason}", "message": e.message})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    auth._clear_failures(key)
    try:
        emit("server", "info", "system", f"Agent „{agent['device_name']}“ gekoppelt",
             device_name=agent["device_name"], detail={"agent_id": agent["id"]})
    except Exception:  # noqa: BLE001 - Ereignis ist nur Beiwerk
        pass
    return ClaimOut(agent_id=agent["id"], agent_token=token, server_name=pairing.server_name(),
                    version=APP_VERSION, config=AgentConfigOut(**agent_config()))


@router.get("/api/v2/agent/config", response_model=AgentConfigOut, dependencies=[Depends(require_agent)])
def get_agent_config() -> dict:
    return agent_config()
