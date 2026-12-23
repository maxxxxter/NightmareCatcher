"""Browser-Schutz als ASGI-Middleware (in nc.app eingehängt).

- Schreibende Anfragen (POST/PUT/PATCH/DELETE) mit fremdem Origin-Header oder
  ``Sec-Fetch-Site: cross-site`` werden mit 403 abgewiesen (CSRF: eine fremde
  Webseite darf im Browser am Server-PC nicht die Lokal-Ausnahme ausnutzen).
  Agenten und der Bridge-Webhook schicken diese Header nicht und sind daher
  nicht betroffen; geprüft wird nur, wenn ein Header vorhanden ist.
- Alle Antworten verbieten das Einbetten in fremde Seiten (Clickjacking):
  ``X-Frame-Options: DENY`` und ``Content-Security-Policy: frame-ancestors 'none'``.
"""
from __future__ import annotations

import json
from typing import Optional
from urllib.parse import urlsplit

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
SECURITY_HEADERS = (
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
)


def _norm_host(host: str, scheme: str = "http") -> str:
    """'Example:80' (http) -> 'example', '[::1]:8000' -> '[::1]:8000'."""
    h = (host or "").strip().lower()
    default = _DEFAULT_PORTS.get(scheme)
    if default and h.endswith(f":{default}"):
        h = h[: -len(f":{default}")]
    return h


def origin_allowed(origin: str, host: str, forwarded_host: Optional[str] = None,
                   scheme: str = "http") -> bool:
    """True, wenn der Origin-Header zum Host passt (gleiche Herkunft)."""
    if not origin or origin == "null":
        return False
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if not parts.netloc:
        return False
    o = _norm_host(parts.netloc, parts.scheme)
    candidates = {_norm_host(host, scheme), _norm_host(host, parts.scheme)}
    if forwarded_host:
        first = forwarded_host.split(",")[0]
        candidates |= {_norm_host(first, scheme), _norm_host(first, parts.scheme)}
    return o in candidates


def _headers(scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}


def cross_site_reason(method: str, headers: dict[str, str], scheme: str = "http") -> Optional[str]:
    """Grund für eine Abweisung oder None, wenn die Anfrage durchgelassen wird."""
    if method.upper() not in WRITE_METHODS:
        return None
    if headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return "Anfrage von einer fremden Webseite (Sec-Fetch-Site: cross-site) abgewiesen."
    origin = headers.get("origin")
    if origin is not None and not origin_allowed(origin.strip(), headers.get("host", ""),
                                                 headers.get("x-forwarded-host"), scheme):
        return "Anfrage von einer fremden Webseite (Origin passt nicht zum Host) abgewiesen."
    return None


async def _send_json(send, status: int, detail: str, extra: tuple = ()) -> None:
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())] + list(SECURITY_HEADERS) + list(extra)})
    await send({"type": "http.response.body", "body": body})


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        reason = cross_site_reason(scope.get("method", ""), headers, scope.get("scheme", "http"))
        if reason:
            await _send_json(send, 403, reason)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers") or []}
                message = dict(message)
                message["headers"] = list(message.get("headers") or []) + [
                    (k, v) for k, v in SECURITY_HEADERS if k not in existing]
            await send(message)

        await self.app(scope, receive, send_with_headers)
