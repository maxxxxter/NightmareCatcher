"""Rollenwechsel an diesem PC (P14): Agent eines anderen Heimnetz-Servers werden.

- ``GET  /api/v2/role``                 Rolle, Server, Stand des Hochladens
- ``POST /api/v2/role/check``           Server-Adresse und Agent-Token (oder Kopplungscode) prüfen, ohne Wechsel
- ``POST /api/v2/role/agent``           Wechsel: dieser PC meldet an den Server, Historie wird hochgeladen.
                                        Statt des Agent-Tokens geht der 6-stellige Kopplungscode des
                                        Servers (Regel 3): Dieser PC koppelt sich dann zuerst (P13).
- ``POST /api/v2/role/standalone``      zurück zur eigenen Auswertung
- ``POST /api/v2/role/upload/retry``    Hochladen erneut anstoßen
- ``GET  /api/v2/role/discover``        Heimnetz-Server per mDNS suchen (für die Adresse im Formular)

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
    pairing_code: str = Field("", max_length=20, description="6-stelliger Kopplungscode statt Agent-Token")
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
            body = (v.json() or {}) if v.status_code == 200 else {}
            version = body.get("current") or body.get("version")   # /api/version liefert "current"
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


def _code_digits(code: str) -> str:
    return "".join(ch for ch in str(code or "") if ch.isdigit())


def check_pairing(url: str, code: str, client=None) -> dict:
    """Prüfung mit Kopplungscode: Server erreichbar, Server-Modul an, Kopplung offen.
    Der Code wird dabei nicht eingelöst (er gilt nur einmal)."""
    import httpx
    try:
        url = role.normalize_url(url)
    except role.RoleError as e:
        return {"ok": False, "message": str(e)}
    if len(_code_digits(code)) != 6:
        return {"ok": False, "message": "Der Kopplungscode hat 6 Ziffern."}
    own = client is None
    client = client or httpx.Client(timeout=CHECK_TIMEOUT_S, trust_env=False)
    try:
        try:
            r = client.get(url + "/api/v2/pairing/info")
        except httpx.HTTPError:
            return {"ok": False, "reachable": False,
                    "message": "Unter dieser Adresse antwortet kein NightmareCatcher."}
        if r.status_code in (401, 403, 409):  # 401: Stufe 1 sperrt die API ohne Sitzung
            return {"ok": False, "reachable": True, "server_module": False,
                    "message": "Dort läuft NightmareCatcher ohne Server-Modul. Am Ziel-PC zuerst "
                               "„Dieses Gerät ist der Heimnetz-Server“ einschalten."}
        try:
            info = r.json() if r.status_code == 200 else None
        except ValueError:
            info = None
        if not isinstance(info, dict) or info.get("app") != "NightmareCatcher":
            return {"ok": False, "reachable": True,
                    "message": "Unter dieser Adresse läuft kein NightmareCatcher 2.1 mit Kopplung."}
        if not info.get("pairing_open"):
            return {"ok": False, "reachable": True, "server_module": True, "version": info.get("version"),
                    "message": "Am Server ist gerade kein Kopplungscode offen. Dort unter Einstellungen → "
                               "Server-Modul einen neuen Code erzeugen."}
        return {"ok": True, "reachable": True, "server_module": True, "version": info.get("version"),
                "message": f"Server „{info.get('server_name') or url}“ gefunden, Kopplung ist offen."}
    finally:
        if own:
            client.close()


def claim_with_code(url: str, code: str, client=None) -> tuple[str, Optional[str]]:
    """Löst den Kopplungscode am Server ein (wie ein Agent, P13). Gibt (Token, Servername)."""
    import httpx

    from ncommon.version import APP_VERSION

    from nc.migration.uploader import source_identity
    url = role.normalize_url(url)
    digits = _code_digits(code)
    if len(digits) != 6:
        raise role.RoleError("Der Kopplungscode hat 6 Ziffern.")
    device_id, name = source_identity()
    body = {"code": digits, "device_name": name, "device_id": device_id, "agent_version": APP_VERSION}
    own = client is None
    client = client or httpx.Client(timeout=10.0, trust_env=False)
    try:
        try:
            r = client.post(url + "/api/v2/pairing/claim", json=body)
        except httpx.HTTPError:
            raise role.RoleError("Unter dieser Adresse antwortet kein NightmareCatcher.") from None
        if r.status_code == 200:
            data = r.json()
            token = str((data or {}).get("agent_token") or "")
            if not token:
                raise role.RoleError("Unerwartete Antwort des Servers.")
            return token, (data.get("server_name") or None)
        try:
            d = r.json().get("detail")
        except Exception:  # noqa: BLE001
            d = None
        msg = d.get("message") if isinstance(d, dict) else (d if isinstance(d, str) else "")
        if r.status_code == 429:
            msg = "Zu viele falsche Codes von diesem PC. Bitte einige Minuten warten."
        elif r.status_code in (403, 409):  # 401 heißt hier: Code falsch (Meldung vom Server)
            msg = "Dort läuft NightmareCatcher ohne Server-Modul."
        raise role.RoleError(msg or f"Kopplung abgelehnt (HTTP {r.status_code}).")
    finally:
        if own:
            client.close()


@router.post("/api/v2/role/check", response_model=RoleCheckOut, dependencies=[Depends(require_admin)])
def post_check(payload: RoleAgentIn) -> dict:
    if payload.pairing_code.strip() and not payload.agent_token.strip():
        return check_pairing(payload.server_url, payload.pairing_code)
    return check_server(payload.server_url, payload.agent_token)


@router.post("/api/v2/role/agent", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_agent(payload: RoleAgentIn) -> dict:
    try:
        token, name = payload.agent_token, payload.server_name
        if payload.pairing_code.strip() and not token.strip():
            role.ensure_can_switch()
            pre = check_pairing(payload.server_url, payload.pairing_code)
            if not pre.get("ok"):
                raise role.RoleError(pre.get("message") or "Server nicht bereit zum Koppeln.")
            token, claimed_name = claim_with_code(payload.server_url, payload.pairing_code)
            name = name or claimed_name
        return role.switch_to_agent(payload.server_url, token, name)
    except role.RoleError as e:
        raise _role_error(e) from e


class DiscoveredOut(_M):
    name: str
    url: str
    version: str = ""


@router.get("/api/v2/role/discover", response_model=list[DiscoveredOut], dependencies=[Depends(require_admin)])
def get_discover() -> list[dict]:
    """Sucht NightmareCatcher-Server im Heimnetz (mDNS, ca. 3 s). Die eigene Ankündigung
    taucht nicht auf, weil ein PC mit Server-Modul nicht Agent werden kann."""
    from ncommon.discovery import discover
    if role._server_module_on():
        return []
    return [{"name": e["name"], "url": e["url"], "version": e.get("version") or ""} for e in discover(3.0)]


@router.post("/api/v2/role/standalone", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_standalone() -> dict:
    return role.switch_to_standalone()


@router.post("/api/v2/role/upload/retry", response_model=RoleOut, dependencies=[Depends(require_admin)])
def post_retry() -> dict:
    try:
        return role.retry_upload()
    except role.RoleError as e:
        raise _role_error(e) from e
