"""Ausbaustufe und lokale Sitzung (Konzept 2.1, P11).

GET /api/v2/meta/capabilities  Stufe, Bindung, Funktionsumfang (Vertrag: docs/api-v2.md)
GET /session/start             tauscht ein Start-Token gegen das Sitzungs-Cookie (core.session)
POST /api/v2/meta/setup        Einrichtungsassistent abgeschlossen/übersprungen/zurücksetzen (P15)
POST /api/v2/meta/ui/open-browser  Oberfläche zusätzlich im Browser öffnen (P15, aus dem Fenster)
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from nc.core import auth, capabilities, session, setup
from nc.core.registry import register_router

router = APIRouter(tags=["meta"])
register_router(router)


@router.get("/api/v2/meta/capabilities")
def get_capabilities(request: Request) -> dict:
    """Ohne Sitzung abrufbar. Stufe, Bindung und Status je Funktion; die Oberfläche
    zeigt damit Hinweise ("Volle Funktion mit Server-Modul") statt gesperrter Knöpfe."""
    data = capabilities.snapshot()
    data["access"]["session"] = auth.is_local(request) and session.request_has_session(request)
    # P15: Status in Stufe 1 je Funktion (für den Vergleich im Einrichtungsassistenten).
    for fid, entry in data["features"].items():
        entry["local_status"] = capabilities.BY_ID[fid].local
    data["setup"] = setup.state()
    # P17, Regel 1: in Stufe 1 per mDNS gefundene Heimnetz-Server (Hinweis „Anschließen“).
    try:
        from nc.collectors import mdns
        data["network_servers"] = mdns.found_servers()
    except Exception:  # noqa: BLE001
        data["network_servers"] = []
    data["ui"] = _ui_info()
    return data


def _ui_info() -> dict:
    from nc.desktop import launcher
    from nc.settings import store
    try:
        mode = store.get("ui_open_mode")
    except Exception:  # noqa: BLE001
        mode = launcher.MODE_WINDOW
    return {"open_mode": mode if mode in launcher.MODES else launcher.MODE_WINDOW,
            "desktop": launcher.active() is not None,
            "window_supported": launcher.window_supported()}


@router.post("/api/v2/meta/setup", dependencies=[Depends(auth.require_admin)])
def post_setup(payload: dict = Body(default={})) -> dict:
    """{"completed": true, "choice": "local"|"server"|"skipped"}; {"completed": false} zeigt
    den Assistenten beim nächsten Öffnen wieder. Die Stufe selbst schaltet der Assistent
    über PUT /api/v2/admin/settings (server_module_enabled)."""
    try:
        return setup.set_state(bool(payload.get("completed", True)), payload.get("choice"))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/api/v2/meta/ui/open-browser")
def open_browser(request: Request) -> dict:
    """Aus dem eigenen Fenster: dieselbe Oberfläche im Standard-Browser öffnen (frisches
    Start-Token). Nur wenn ein Desktop-Startadapter läuft (nicht als Dienst)."""
    from nc.desktop import launcher
    if not auth.is_trusted_local(request):     # nur die eigene Oberfläche am PC selbst
        raise HTTPException(status_code=403, detail="Nur am PC selbst mit gültiger Sitzung.")
    active = launcher.active()
    if active is None:
        raise HTTPException(status_code=409, detail={"code": "no_desktop",
                                                     "message": "Kein Desktop-Programm aktiv."})
    active.open_browser()
    return {"success": True}


@router.get(session.START_PATH, include_in_schema=False)
def start_session(request: Request) -> RedirectResponse:
    response = RedirectResponse("/", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    token = request.query_params.get(session.LAUNCH_PARAM)
    if auth.is_local(request) and session.consume_launch_token(token):
        response.headers["Set-Cookie"] = session.cookie_header(session.issue_session())
    return response
