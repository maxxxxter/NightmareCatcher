"""Zugangsregel je Ausbaustufe als ASGI-Middleware (Konzept 2.1, P11).

Gilt für alle Pfade unter /api/ (Oberfläche, Bilder und /session/start bleiben frei):

Stufe 1 (lokal, Server-Modul aus):
- Anfragen, die nicht vom PC selbst kommen (siehe core.auth.is_local: Loopback,
  lokaler Host-Header, kein Proxy), werden mit 403 ``server_module_off`` abgewiesen.
  Normalerweise kommen sie gar nicht an, weil nur 127.0.0.1 gebunden ist.
- Vom PC selbst braucht jede Anfrage ein gültiges Sitzungs-Token (core.session),
  sonst 401 ``session_required``. Ausnahmen: LOCAL_OPEN_PATHS.

Stufe 2 (Server-Modul an):
- Lesen bleibt im Heimnetz offen wie bisher; Admin-Bereich per Admin-Passwort,
  Agenten per Agent-Token (core.auth).
- Die Admin-Ausnahme für den Server-PC selbst gilt nur mit Sitzungs-Token
  (core.auth.require_admin fragt das ab).

Beide Stufen: Wird das Sitzungs-Token als Cookie geschickt, braucht eine
schreibende Anfrage einen passenden Origin-Header oder ``Sec-Fetch-Site:
same-origin`` (Browser schicken das immer mit). Fremder Origin wird schon in
core.security abgewiesen; hier geht es um Anfragen ganz ohne Herkunftsangabe.
"""
from __future__ import annotations

import json

from starlette.requests import Request

from nc.core import auth, capabilities, session
from nc.core.security import SECURITY_HEADERS, WRITE_METHODS, origin_allowed

# Ohne Sitzungs-Token vom PC selbst erreichbar (auch in Stufe 1):
LOCAL_OPEN_PATHS = frozenset({
    "/api/ping",                    # Lebenszeichen
    "/api/version",                 # Versionsabfrage
    "/api/v2/meta/capabilities",    # Stufe/Funktionen (Oberfläche entscheidet damit, was sie zeigt)
    "/api/v2/home-health",          # Karte "Heimnetz" im Speed-Monitor am selben PC
    "/api/v2/bridge/webhook",       # Speed-Monitor-Webhook, hat eigenes Token
})


async def _deny(send, status: int, code: str, message: str) -> None:
    body = json.dumps({"detail": message, "code": code}, ensure_ascii=False).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())] + list(SECURITY_HEADERS)})
    await send({"type": "http.response.body", "body": body})


def _has_same_origin_evidence(headers: dict[str, str]) -> bool:
    if headers.get("sec-fetch-site", "").strip().lower() == "same-origin":
        return True
    origin = headers.get("origin")
    return bool(origin) and origin_allowed(origin.strip(), headers.get("host", ""), headers.get("x-forwarded-host"))


class AccessMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        request = Request(scope)
        local = auth.is_local(request)
        stage = capabilities.stage()

        if not local:
            if stage == capabilities.STAGE_LOCAL:
                await _deny(send, 403, "server_module_off",
                            "Zugriff von anderen Geräten ist aus. Am PC unter Einstellungen → Server-Modul "
                            "einschalten, damit andere Geräte und Agenten NightmareCatcher erreichen.")
                return
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in request.headers.items()}
        secret, source = session.from_headers(headers)
        valid = session.is_valid(secret)
        if not valid and stage == capabilities.STAGE_LOCAL and path not in LOCAL_OPEN_PATHS:
            await _deny(send, 401, "session_required",
                        "Sitzung abgelaufen oder fehlt. Bitte NightmareCatcher über das Tray-Symbol "
                        "(„Dashboard öffnen“) oder das Startmenü neu öffnen.")
            return
        if valid and source == "cookie" and scope.get("method", "").upper() in WRITE_METHODS \
                and not _has_same_origin_evidence(headers):
            await _deny(send, 403, "origin_required",
                        "Schreibende Anfrage ohne Herkunftsangabe (Origin) abgewiesen.")
            return
        await self.app(scope, receive, send)
