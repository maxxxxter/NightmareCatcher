"""Dauerdienst (P16): Start-Adresse für Tray/Fenster und Dienst-Status.

POST /session/launch               Start-Adresse gegen den Schlüssel aus ui-key (launch.uikey)
GET  /api/v2/admin/service         Startart, Datenordner, Dienst eingerichtet/läuft
POST /api/v2/admin/service/install Desktop übergibt an den Dienst (UAC-Abfrage am PC)

/session/launch liegt bewusst außerhalb von /api/: Es braucht kein Sitzungs-Token
(der Aufrufer will ja erst eines), sondern den Schlüssel aus dem Datenordner. Nur vom
PC selbst, nur ohne Origin-Header (Browser schicken bei POST immer einen mit).
"""
from __future__ import annotations

import hmac
import threading

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from nc.core import auth, runtime, session
from nc.core.registry import register_router

router = APIRouter(tags=["service"])
register_router(router)

LAUNCH_PATH = "/session/launch"
UI_KEY_HEADER = "x-nc-ui-key"


def _denied() -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": "Start-Adresse abgelehnt.", "code": "launch_denied"},
                        headers={"Cache-Control": "no-store"})


@router.post(LAUNCH_PATH, include_in_schema=False)
def launch(request: Request):
    expected = runtime.ui_key_hash()
    key = request.headers.get(UI_KEY_HEADER, "")
    if not expected or not key or not auth.is_local(request) or "origin" in request.headers:
        return _denied()
    from nc.launch.uikey import key_hash
    if not hmac.compare_digest(key_hash(key), expected):
        return _denied()
    base = f"http://127.0.0.1:{request.url.port or 80}"
    return JSONResponse({"launch_url": session.launch_url(base)}, headers={"Cache-Control": "no-store"})


def service_status() -> dict:
    from nc.launch import winservice
    state = winservice.query_state()
    return {
        "mode": runtime.mode(),
        "data_dir": str(runtime.data_dir()) if runtime.data_dir() else None,
        "service": {
            "supported": winservice.is_supported(),
            "installed": state is not None,
            "state": state,                 # running | stopped | start_pending | stop_pending | None
        },
        # Desktop kann sich an den Dienst übergeben (Tray-Menü oder Knopf in der Oberfläche).
        "install_available": runtime.mode() == runtime.MODE_DESKTOP and runtime.install_handler() is not None,
    }


@router.get("/api/v2/admin/service", dependencies=[Depends(auth.require_admin)])
def get_service() -> dict:
    return service_status()


@router.post("/api/v2/admin/service/install", dependencies=[Depends(auth.require_admin)], status_code=202)
def install_service(request: Request):
    if not auth.is_trusted_local(request):
        # Die UAC-Abfrage erscheint am PC selbst; von anderen Geräten aus ergibt das keinen Sinn.
        return JSONResponse(status_code=403, content={
            "detail": "Einrichten als Dienst geht nur am PC selbst.", "code": "local_only"})
    handler = runtime.install_handler()
    if runtime.mode() != runtime.MODE_DESKTOP or handler is None:
        return JSONResponse(status_code=409, content={
            "detail": "Einrichten als Dienst geht nur aus dem Desktop-Programm unter Windows.",
            "code": "service_install_unavailable"})
    # Erst antworten, dann übergeben: der Kern dieses Prozesses wird dabei beendet.
    threading.Timer(0.5, handler).start()
    return {"status": "started",
            "detail": "Windows fragt gleich nach Administratorrechten. Danach läuft NightmareCatcher als Dienst."}
