"""Ausbaustufe und lokale Sitzung (Konzept 2.1, P11).

GET /api/v2/meta/capabilities  Stufe, Bindung, Funktionsumfang (Vertrag: docs/api-v2.md)
GET /session/start             tauscht ein Start-Token gegen das Sitzungs-Cookie (core.session)
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from nc.core import auth, capabilities, session
from nc.core.registry import register_router

router = APIRouter(tags=["meta"])
register_router(router)


@router.get("/api/v2/meta/capabilities")
def get_capabilities(request: Request) -> dict:
    """Ohne Sitzung abrufbar. Stufe, Bindung und Status je Funktion; die Oberfläche
    zeigt damit Hinweise ("Volle Funktion mit Server-Modul") statt gesperrter Knöpfe."""
    data = capabilities.snapshot()
    data["access"]["session"] = auth.is_local(request) and session.request_has_session(request)
    return data


@router.get(session.START_PATH, include_in_schema=False)
def start_session(request: Request) -> RedirectResponse:
    response = RedirectResponse("/", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    token = request.query_params.get(session.LAUNCH_PARAM)
    if auth.is_local(request) and session.consume_launch_token(token):
        response.headers["Set-Cookie"] = session.cookie_header(session.issue_session())
    return response
