"""Lokales Sitzungs-Token (Konzept 2.1, Regel 4).

Loopback ist nicht automatisch vertrauenswürdig: Andere Programme am PC und
fremde Webseiten im Browser erreichen 127.0.0.1 ebenfalls. Deshalb bekommt nur
die eigene Oberfläche ein Sitzungs-Token.

Ablauf:
1. Beim Öffnen der Oberfläche (Programmstart, Tray "Dashboard öffnen", später das
   eigene Fenster aus P15) erzeugt der Prozess ein **Start-Token**:
   ``issue_launch_token()``. Es gilt einmal und nur 120 Sekunden und steht nur im
   Speicher dieses Prozesses.
2. Der Browser öffnet ``/session/start?launch_token=...``. Der Server tauscht das
   Start-Token gegen ein **Sitzungs-Geheimnis** und setzt es als Cookie
   ``nc_session`` (HttpOnly, SameSite=Strict, 90 Tage). Danach leitet er auf "/"
   weiter, das Token verschwindet aus Adresszeile und Verlauf.
3. Jede API-Anfrage vom eigenen PC trägt das Cookie mit. Programme ohne Browser
   (z. B. das eingebettete Fenster) dürfen stattdessen den Header
   ``X-NC-Session`` schicken.

Sitzungs-Geheimnisse liegen nur als SHA-256-Hash in der DB (Schlüssel außerhalb
des Einstellungs-Schemas, also kein Export/Import). Es werden höchstens
``MAX_SESSIONS`` gemerkt; das älteste fällt heraus. Nach 90 Tagen verfällt eine
Sitzung auch serverseitig (nicht nur das Cookie im Browser). Lesezeichen funktionieren
also auch nach einem Neustart, solange das Cookie gilt.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from nc.db import repo_settings

COOKIE = "nc_session"
HEADER = "x-nc-session"
LAUNCH_PARAM = "launch_token"
START_PATH = "/session/start"
SETTING_KEY = "ui_session_hashes"
MAX_SESSIONS = 8
LAUNCH_TTL_SECONDS = 120
COOKIE_MAX_AGE = 90 * 24 * 3600

_lock = threading.Lock()
_launch_tokens: dict[str, float] = {}   # Hash des Start-Tokens -> Ablaufzeit


def _h(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# --- Start-Token (einmalig, kurzlebig, nur im Speicher) ------------------------

def issue_launch_token() -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for k in [k for k, exp in _launch_tokens.items() if exp < now]:
            del _launch_tokens[k]
        _launch_tokens[_h(token)] = now + LAUNCH_TTL_SECONDS
    return token


def launch_url(base_url: str) -> str:
    """Adresse zum Öffnen der Oberfläche mit frischem Start-Token."""
    return f"{base_url.rstrip('/')}{START_PATH}?{LAUNCH_PARAM}={issue_launch_token()}"


def consume_launch_token(token: Optional[str]) -> bool:
    if not token:
        return False
    with _lock:
        exp = _launch_tokens.pop(_h(token), None)
    return exp is not None and exp >= time.time()


def reset() -> None:
    """Für Tests: alle Start-Tokens vergessen."""
    with _lock:
        _launch_tokens.clear()


# --- Sitzungs-Geheimnis (Cookie/Header) ----------------------------------------

def _stored() -> list[dict]:
    """Gespeicherte, noch nicht abgelaufene Sitzungen (Ablauf serverseitig wie das Cookie)."""
    value = repo_settings.get(SETTING_KEY) or []
    oldest = time.time() - COOKIE_MAX_AGE
    return [e for e in value if isinstance(e, dict) and isinstance(e.get("h"), str)
            and isinstance(e.get("ts"), (int, float)) and e["ts"] >= oldest]


def issue_session() -> str:
    """Neues Sitzungs-Geheimnis anlegen und zurückgeben (für Cookie oder Header)."""
    secret = secrets.token_urlsafe(32)
    with _lock:
        entries = _stored()
        entries.append({"h": _h(secret), "ts": time.time()})
        repo_settings.set(SETTING_KEY, entries[-MAX_SESSIONS:])
    return secret


def is_valid(secret: Optional[str]) -> bool:
    if not secret:
        return False
    digest = _h(secret)
    try:
        entries = _stored()
    except Exception:  # noqa: BLE001 - DB nicht offen
        return False
    ok = False
    for e in entries:
        ok |= hmac.compare_digest(e["h"], digest)
    return ok


def revoke_all() -> None:
    repo_settings.set(SETTING_KEY, [])


def from_headers(headers: dict[str, str]) -> tuple[Optional[str], str]:
    """(Geheimnis, Quelle) aus Header-Dict mit kleingeschriebenen Namen.
    Quelle ist "header", "cookie" oder ""."""
    value = (headers.get(HEADER) or "").strip()
    if value:
        return value, "header"
    cookie = headers.get("cookie") or ""
    for part in cookie.split(";"):
        name, _, val = part.strip().partition("=")
        if name == COOKIE and val:
            return val.strip(), "cookie"
    return None, ""


def request_has_session(request) -> bool:
    headers = {k.lower(): v for k, v in request.headers.items()}
    secret, _ = from_headers(headers)
    return is_valid(secret)


def cookie_header(secret: str) -> str:
    return (f"{COOKIE}={secret}; Path=/; Max-Age={COOKIE_MAX_AGE}; HttpOnly; SameSite=Strict")
