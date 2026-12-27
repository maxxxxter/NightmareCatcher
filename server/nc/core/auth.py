"""Zugangsschutz.

Admin-Bereich (Einstellungen, Export, Verbindungstests):
- Vom Server-PC selbst (127.0.0.1/::1) erlaubt, wenn die Anfrage das lokale
  Sitzungs-Token trägt (core.session, Konzept 2.1 Regel 4) - und nur, wenn die
  Anfrage nicht über einen Reverse-Proxy kommt (Forwarded-/X-Forwarded-For-/
  X-Real-IP-Header). Sonst wäre über einen lokalen Proxy jeder "lokal".
  Zusätzlich muss der Host-Header localhost/127.0.0.1/[::1] sein (beliebiger
  Port): Schutz gegen DNS-Rebinding, bei dem eine fremde Webseite im Browser
  am Server-PC unter ihrem eigenen Namen auf 127.0.0.1 zugreift.
- Von anderen Geräten nur mit Admin-Passwort (Header X-Admin-Password,
  URL-kodiert). Ohne Passwort ist der Bereich nur am Server-PC erreichbar.
- Nach 5 falschen Passwörtern in 5 Minuten wird die Adresse für den Rest des
  Fensters mit 429 abgewiesen. Ein fehlender/leerer Header ist 401, zählt aber
  nicht als Fehlversuch (Neuladen der Seite sperrt nicht).

Agenten (POST /api/report, /api/v2/traceroute, /api/v2/agent/*):
- Nur mit Server-Modul (core.capabilities, Funktion "agents"), sonst 409.
- Agenten schicken ihr Token als Header X-Agent-Token (oder Authorization:
  Bearer ...): entweder das gemeinsame agent_token aus den Einstellungen oder
  das eigene Token aus der Kopplung (core.pairing, P13).
- Ohne gemeinsames Token und ohne gekoppelten Agenten bleibt der Empfang offen
  (abwärtskompatibel zu v1.x-Agenten). Ab dem ersten gekoppelten Agenten nicht mehr.
- Falsche Tokens zählen wie falsche Admin-Passwörter (eigener Zähler je
  Adresse): nach 5 Fehlversuchen in 5 Minuten 429 mit Retry-After.

Das Admin-Passwort liegt nur als gesalzener PBKDF2-Hash in der DB und ist
kein Teil der normalen Einstellungen (kein Export/Import).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Optional
from urllib.parse import unquote

from fastapi import HTTPException, Request

from nc.db import repo_settings

SETTING_KEY = "admin_password_hash"
HEADER = "x-admin-password"
AGENT_HEADER = "x-agent-token"
_ITERATIONS = 200_000
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-real-ip")

LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 300
_failures: dict[str, deque] = defaultdict(deque)
_fail_lock = threading.Lock()


def _hash(password: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def set_password(password: Optional[str]) -> None:
    """Setzt das Admin-Passwort; leer/None entfernt es wieder."""
    repo_settings.set(SETTING_KEY, _hash(password, secrets.token_bytes(16)) if password else None)


def has_password() -> bool:
    return bool(repo_settings.get(SETTING_KEY))


def check_password(password: Optional[str]) -> bool:
    stored = repo_settings.get(SETTING_KEY)
    if not stored or not password:
        return False
    try:
        _algo, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def client_host(request: Request) -> str:
    host = request.client.host if request.client else ""
    # Dual-Stack-Bindung an "::" (z. B. server.host: "::" unter Linux): IPv4-Verbindungen
    # kommen als IPv4-gemappte Adresse an. ::ffff:127.0.0.1 ist echter Loopback-Verkehr.
    if host.lower().startswith("::ffff:"):
        host = host[7:]
    return host


def host_name(host_header: str) -> str:
    """Hostname aus einem Host-Header ohne Port: 'localhost:8000' -> 'localhost',
    '[::1]:8000' -> '::1'."""
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else ""
    if h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h


def is_local(request: Request) -> bool:
    if client_host(request) not in LOCAL_HOSTS:
        return False
    if any(h in request.headers for h in PROXY_HEADERS):
        return False
    return host_name(request.headers.get("host", "")) in LOCAL_HOSTS


def _prune_failures(host: str, now: float) -> deque:
    dq = _failures[host]
    while dq and now - dq[0] > LOGIN_WINDOW_SECONDS:
        dq.popleft()
    return dq


def _check_rate_limit(host: str, what: str = "Passwörter") -> None:
    now = time.time()
    with _fail_lock:
        dq = _prune_failures(host, now)
        if len(dq) >= LOGIN_MAX_FAILURES:
            wait = int(LOGIN_WINDOW_SECONDS - (now - dq[0])) + 1
            raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                detail=f"Zu viele falsche {what}. Bitte {wait} s warten.")


def _record_failure(host: str) -> None:
    with _fail_lock:
        _failures[host].append(time.time())


def _clear_failures(host: str) -> None:
    with _fail_lock:
        _failures.pop(host, None)


def reset_rate_limit() -> None:
    with _fail_lock:
        _failures.clear()


def is_trusted_local(request: Request) -> bool:
    """Vom PC selbst und mit gültigem Sitzungs-Token (eigene Oberfläche)."""
    from nc.core import session
    return is_local(request) and session.request_has_session(request)


def require_admin(request: Request) -> None:
    """FastAPI-Abhängigkeit für alle geschützten Endpunkte."""
    if is_trusted_local(request):
        return
    if not has_password():
        if is_local(request):
            raise HTTPException(
                status_code=403,
                detail="Keine gültige Sitzung. Bitte NightmareCatcher über das Tray-Symbol "
                       "(„Dashboard öffnen“) oder das Startmenü neu öffnen.",
            )
        raise HTTPException(
            status_code=403,
            detail="Einstellungen sind von anderen Geräten aus gesperrt, solange kein Admin-Passwort "
                   "vergeben ist. Bitte am Server-PC unter Einstellungen → Zugangsschutz ein Passwort festlegen.",
        )
    host = client_host(request)
    _check_rate_limit(host)
    # Der Browser schickt das Passwort URL-kodiert (Header erlauben nur ASCII).
    given = unquote(request.headers.get(HEADER) or "")
    if not given:
        # Kein Passwort mitgeschickt (z. B. Seite neu geladen): kein Fehlversuch.
        raise HTTPException(status_code=401, detail="Admin-Passwort erforderlich oder falsch.")
    if not check_password(given):
        _record_failure(host)
        raise HTTPException(status_code=401, detail="Admin-Passwort erforderlich oder falsch.")
    _clear_failures(host)


def _agent_token_from(request: Request) -> str:
    token = request.headers.get(AGENT_HEADER)
    if token:
        return token
    authz = request.headers.get("authorization") or ""
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return ""


def require_agent(request: Request) -> None:
    """FastAPI-Abhängigkeit für Agent-Endpunkte: nur mit Server-Modul. Angenommen
    werden das gemeinsame agent_token (Einstellungen) und die eigenen Tokens
    gekoppelter Agenten (core.pairing). Offen bleibt der Empfang nur, solange es
    weder ein gemeinsames Token noch einen gekoppelten Agenten gibt."""
    from nc.core import capabilities, pairing
    from nc.settings import store
    if not capabilities.is_available("agents"):
        raise capabilities.unavailable_error("agents")
    expected = str(store.get("agent_token") or "")
    paired = pairing.has_agents()
    if not expected and not paired:
        return
    # Eigener Zähler je Adresse (gleiche Regel wie beim Admin-Passwort: 5 Fehler in 5 Minuten).
    key = f"agent:{client_host(request)}"
    _check_rate_limit(key, "Agent-Tokens")
    given = _agent_token_from(request)
    ok = bool(expected) and hmac.compare_digest(given.encode(), expected.encode())
    if not ok and paired and given:
        agent_id = pairing.verify_token(given)
        if agent_id:
            request.state.paired_agent_id = agent_id
            ok = True
    if not ok:
        if given:  # fehlendes Token (alter Agent) ist kein Rateversuch
            _record_failure(key)
        raise HTTPException(status_code=401, detail="Agent-Token fehlt oder ist falsch. "
                                                    "Agent am Server neu koppeln.")
    _clear_failures(key)
