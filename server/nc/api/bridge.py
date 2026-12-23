"""Endpunkte der Speed-Monitor-Brücke (Paket P4).

- ``POST /api/v2/bridge/webhook``  Webhook des Speed-Monitors (Token, siehe unten)
- ``GET  /api/v2/home-health``     Ampel „Heimnetz“ für den Speed-Monitor (offen, nur lesend)
- ``GET  /api/v2/bridge/status``   Zustand der Brücke und aktueller Internet-Kontext (offen)
- ``POST /api/v2/bridge/test``     Prometheus-Adresse testen (Admin)

Token für den Webhook (Einstellung ``bridge_webhook_token``), eine der drei Arten:

1. Header ``X-NC-Token: <token>``
2. Header ``Authorization: Bearer <token>``
3. Query ``?token=<token>`` (für Absender, bei denen sich nur die URL einstellen lässt)

Ohne gesetztes Token nimmt der Server keine Webhooks an (403). Nach 10 falschen
Tokens in 5 Minuten wird die Adresse für den Rest des Fensters mit 429 abgewiesen.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import threading
import time
from collections import defaultdict, deque
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ValidationError

from nc.api.models import BridgeWebhookIn, HomeHealthOut, StatusOut
from nc.bridge import context, home_health, prometheus, webhook
from nc.core.auth import client_host, require_admin
from nc.core.registry import register_router
from nc.settings import store as settings

router = APIRouter(tags=["bridge"])
register_router(router)

TOKEN_HEADER = "x-nc-token"
MAX_BODY_BYTES = 64 * 1024
FAIL_MAX = 10
FAIL_WINDOW_S = 300

_fail_lock = threading.Lock()
_fails: dict[str, deque] = defaultdict(deque)


def reset_rate_limit() -> None:
    with _fail_lock:
        _fails.clear()


def _token_from(request: Request) -> str:
    tok = request.headers.get(TOKEN_HEADER)
    if tok:
        return tok.strip()
    authz = request.headers.get("authorization") or ""
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return (request.query_params.get("token") or "").strip()


def _check_token(request: Request) -> None:
    expected = str(settings.get("bridge_webhook_token") or "")
    if not expected:
        raise HTTPException(status_code=403, detail="Webhook-Empfang ist aus: in den Einstellungen unter "
                                                    "Speed-Monitor zuerst ein Token festlegen.")
    host = client_host(request)
    now = time.time()
    with _fail_lock:
        dq = _fails[host]
        while dq and now - dq[0] > FAIL_WINDOW_S:
            dq.popleft()
        if len(dq) >= FAIL_MAX:
            wait = int(FAIL_WINDOW_S - (now - dq[0])) + 1
            raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                detail=f"Zu viele falsche Tokens. Bitte {wait} s warten.")
    if not hmac.compare_digest(_token_from(request).encode(), expected.encode()):
        with _fail_lock:
            _fails[host].append(now)
        raise HTTPException(status_code=401, detail="Webhook-Token fehlt oder ist falsch.")
    with _fail_lock:
        _fails.pop(host, None)


@router.post("/api/v2/bridge/webhook", response_model=StatusOut)
async def bridge_webhook(request: Request) -> StatusOut:
    _check_token(request)
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Webhook zu groß (höchstens 64 KB).")
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Webhook zu groß (höchstens 64 KB).")
    try:
        data = json.loads(body or b"{}")
        if not isinstance(data, dict):
            raise ValueError("kein JSON-Objekt")
        payload = BridgeWebhookIn.model_validate(data)
    except (ValueError, ValidationError) as e:
        raise HTTPException(status_code=422, detail=f"Ungültiger Webhook: {e}") from e
    await asyncio.to_thread(webhook.handle, payload.model_dump())
    return StatusOut(status="ok")


@router.get("/api/v2/home-health", response_model=HomeHealthOut)
def get_home_health() -> dict:
    return home_health.compute()


@router.get("/api/v2/bridge/status")
def bridge_status() -> dict:
    """Zustand der Brücke (für die Einstellungen- und Übersichtsseite)."""
    st = prometheus.status()
    return {
        "enabled": bool(settings.get("bridge_enabled")),
        "prom_configured": bool((settings.get("bridge_prom_url") or "").strip()),
        "webhook_token_set": bool(settings.get("bridge_webhook_token")),
        "prometheus": {
            "last_ok_ts": st["last_ok_ts"], "last_attempt_ts": st["last_attempt_ts"],
            "last_error": st["last_error"], "consecutive_failures": st["consecutive_failures"],
            "wan": st["wan"],
        },
        "wan_context": context.current(),
        "ts": time.time(),
    }


class BridgeTestIn(BaseModel):
    url: Optional[str] = None


@router.post("/api/v2/bridge/test", dependencies=[Depends(require_admin)])
async def bridge_test(body: BridgeTestIn) -> dict:
    """Prometheus-Adresse prüfen (übergebene, sonst gespeicherte). Speichert nichts."""
    url = (body.url or settings.get("bridge_prom_url") or "").strip()
    if not url:
        return {"ok": False, "message": "Keine Adresse angegeben."}
    try:
        wan, ctx = await prometheus.read_once(url)
    except prometheus.BridgeError as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": f"Speed-Monitor erreichbar{f' ({wan})' if wan else ''}.",
            "wan": wan, "values": ctx}
