"""Rollenwechsel an diesem PC (P14): Agent eines anderen Heimnetz-Servers werden.

- ``GET  /api/v2/role``                 Rolle, Server, Stand des Hochladens
- ``POST /api/v2/role/check``           Server-Adresse und Agent-Token prüfen (ohne Wechsel)
- ``POST /api/v2/role/agent``           Wechsel: dieser PC meldet an den Server, Historie wird hochgeladen
- ``POST /api/v2/role/standalone``      zurück zur eigenen Auswertung
- ``POST /api/v2/role/upload/retry``    Hochladen erneut anstoßen

Schreibende Endpunkte brauchen Admin-Rechte (am PC selbst: Sitzungs-Token der
eigenen Oberfläche). Die Kopplung (P13) kann statt der Endpunkte direkt
``nc.core.role.switch_to_agent(url, token)`` aufrufen.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from nc.core import role
from nc.core.auth import require_admin
from nc.core.registry import register_router

router = APIRouter(tags=["role"])
register_router(router)

CHECK_TIMEOUT_S = 5.0


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class UpstreamOut(_M):
    url: str
    name: Optional[str] = None
    token_set: bool = False


class UploadOut(_M):
    state: str = Field(description="none | pending | running | done | failed")
    error: Optional[str] = None
    attempts: int = 0
    finished_ts: Optional[float] = None
    progress: dict[str, dict[str, Any]] = Field(default_factory=dict)


class RoleOut(_M):
    role: str = Field(description="standalone | agent")
    stage: str
    server_module_enabled: bool
    unifi_poller: bool = Field(description="Fragt diese Instanz UniFi ab? (Regel 1)")
    upstream: Optional[UpstreamOut] = None
    last_upstream: Optional[UpstreamOut] = None
    switched_ts: Optional[float] = None
    upload: UploadOut
    paused_loops: list[str] = Field(default_factory=list)


class RoleAgentIn(_M):
    server_url: str = Field(min_length=1, max_length=200)
    agent_token: str = Field("", max_length=200)
    server_name: Optional[str] = Field(None, max_length=80)


class RoleCheckOut(_M):
    ok: bool
    reachable: bool = False
    server_module: Optional[bool] = None
    token_ok: Optional[bool] = None
    version: Optional[str] = None
    message: str


def _role_error(e: role.RoleError) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": "role_change_refused", "message": str(e)})


@router.get("/api/v2/role", response_model=RoleOut)
def get_role() -> dict:
    return role.state()


def check_server(url: str, agent_token: str = "", client=None) -> dict:
    """Ist unter ``url`` ein NightmareCatcher mit Server-Modul, und nimmt er das Token an?"""
    import httpx

    from nc.migration.uploader import HttpTransport, UploadError, source_identity
    try:
        url = role.normalize_url(url)
    except role.RoleError as e:
        return {"ok": False, "message": str(e)}
    own = client is None
    client = client or httpx.Client(timeout=CHECK_TIMEOUT_S, trust_env=False)
    try:
        try:
            r = client.get(url + "/api/v2/meta/capabilities")
        except httpx.HTTPError:
            return {"ok": False, "reachable": False,
                    "message": "Unter dieser Adresse antwortet kein NightmareCatcher."}
        if r.status_code == 403:
            return {"ok": False, "reachable": True, "server_module": False,
                    "message": "Dort läuft NightmareCatcher ohne Server-Modul. Am Ziel-PC zuerst "
                               "„Dieses Gerät ist der Heimnetz-Server“ einschalten."}
        try:
            caps = r.json()
        except ValueError:
            caps = None
        if r.status_code != 200 or not isinstance(caps, dict) or "stage" not in caps:
            return {"ok": False, "reachable": True, "message": "Unter dieser Adresse läuft kein NightmareCatcher 2.1."}
        if caps.get("stage") != "server":
            return {"ok": False, "reachable": True, "server_module": False,
                    "message": "Dort läuft NightmareCatcher ohne Server-Modul."}
        version = None
        try:
            v = client.get(url + "/api/version")
            version = (v.json() or {}).get("version") if v.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            version = None
        try:
            HttpTransport(url, agent_token, client=client).status(source_identity()[0])
        except UploadError as e:
            token_bad = "Token" in str(e)
            return {"ok": False, "reachable": True, "server_module": True, "token_ok": False if token_bad else None,
                    "version": version, "message": str(e)}
        return {"ok": True, "reachable": True, "server_module": True, "token_ok": True, "version": version,
                "message": "Server gefunden, Agent-Token passt."}
    finally:
        if own:
            client.close()


@router.post("/api/v2/role/check", response_model=RoleCheckOut, dependencies=[Depends(require_admin)])
def post_check(payload: RoleAgentIn) -> dict:
    return check_server(payload.server_url, payload.agent_token)


@router.post("/api/v2/role/agent", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_agent(payload: RoleAgentIn) -> dict:
    try:
        return role.switch_to_agent(payload.server_url, payload.agent_token, payload.server_name)
    except role.RoleError as e:
        raise _role_error(e) from e


@router.post("/api/v2/role/standalone", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_standalone() -> dict:
    return role.switch_to_standalone()


@router.post("/api/v2/role/upload/retry", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_retry() -> dict:
    try:
        return role.retry_upload()
    except role.RoleError as e:
        raise _role_error(e) from e
