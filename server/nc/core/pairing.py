"""Kopplung von Agenten per Code (Konzept 2.1 Regel 3, Paket P13).

Ablauf:
1. Am Server (Einstellungen → Server-Modul → Agenten koppeln) wird ein
   6-stelliger Kopplungscode erzeugt. Er gilt ``CODE_TTL_SECONDS`` lang, für
   genau eine Kopplung, und liegt nur im Speicher (Neustart = Code weg).
2. Der Agent findet den Server per mDNS (``collectors/mdns.py``) oder über die
   eingegebene Adresse und schickt Code, Gerätename und Geräte-ID an
   ``POST /api/v2/pairing/claim``.
3. Der Server legt den Agenten an und gibt ihm einmalig sein eigenes
   Agent-Token zurück. Gespeichert wird nur der SHA-256-Hash des Tokens
   (Tabelle ``settings``, Schlüssel ``paired_agents``; kein Teil von Export/Import).

Schutz gegen Raten:
- Je Adresse höchstens 5 Fehlversuche in 5 Minuten (gleicher Zähler wie beim
  Admin-Passwort, ``core.auth``), danach 429.
- Insgesamt höchstens ``MAX_CODE_FAILURES`` falsche Codes je erzeugtem Code;
  danach ist der Code verbraucht und am Server muss ein neuer erzeugt werden.
  Bei 10^6 möglichen Codes liegt die Trefferchance damit bei 5 zu einer Million.

Agent-Token:
- Jeder gekoppelte Agent hat ein eigenes Token; ``core.auth.require_agent``
  nimmt es neben dem alten, gemeinsamen ``agent_token`` an.
- Sobald ein Agent gekoppelt ist, ist der Empfang nicht mehr offen: Agenten
  ohne gültiges Token werden abgewiesen (auch ohne gemeinsames Token).
- Ein Agent lässt sich am Server entfernen; sein Token gilt dann sofort nicht mehr.
- Koppelt ein PC mit derselben Geräte-ID erneut, ersetzt der neue Eintrag den alten.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from typing import Optional

from nc.db import repo_settings

STORE_KEY = "paired_agents"
CODE_DIGITS = 6
CODE_TTL_SECONDS = 600
MAX_CODE_FAILURES = 5
LAST_SEEN_WRITE_SECONDS = 60      # last_seen höchstens so oft in die DB schreiben
MAX_AGENTS = 200

_lock = threading.RLock()


@dataclass
class _Code:
    code: str
    created: float
    expires: float
    failures: int = 0


_code: Optional[_Code] = None
_seen_cache: dict[str, float] = {}     # agent_id -> zuletzt gesehen (im Speicher, genau)
_written: dict[str, float] = {}        # agent_id -> zuletzt in die DB geschriebenes last_seen
_hash_index: Optional[dict[str, str]] = None   # token_hash -> agent_id


class PairingError(Exception):
    """Kopplung abgelehnt. ``reason``: invalid | expired | exhausted | none."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


def reset() -> None:
    """Für Tests: Code und Zwischenspeicher vergessen (gespeicherte Agenten bleiben)."""
    global _code, _hash_index
    with _lock:
        _code = None
        _hash_index = None
        _seen_cache.clear()
        _written.clear()


def server_name() -> str:
    try:
        return socket.gethostname() or "NightmareCatcher"
    except Exception:  # noqa: BLE001
        return "NightmareCatcher"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --- Kopplungscode ----------------------------------------------------------------

def new_code(now: Optional[float] = None) -> dict:
    """Erzeugt einen neuen Code (ersetzt einen offenen)."""
    global _code
    now = time.time() if now is None else now
    code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
    with _lock:
        _code = _Code(code=code, created=now, expires=now + CODE_TTL_SECONDS)
        return _code_info(now)


def cancel_code() -> None:
    global _code
    with _lock:
        _code = None


def _code_info(now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    c = _code
    if c is None or now >= c.expires or c.failures >= MAX_CODE_FAILURES:
        return {"code": None, "expires_at": None, "ttl_seconds": 0}
    return {"code": c.code, "expires_at": c.expires, "ttl_seconds": int(c.expires - now)}


def code_info(now: Optional[float] = None) -> dict:
    with _lock:
        return _code_info(now)


def pairing_open(now: Optional[float] = None) -> bool:
    return code_info(now)["code"] is not None


def _normalize_code(code: str) -> str:
    return "".join(ch for ch in str(code or "") if ch.isdigit())


def check_code(code: str, now: Optional[float] = None) -> None:
    """Prüft und verbraucht den Code. Wirft PairingError, zählt Fehlversuche."""
    global _code
    now = time.time() if now is None else now
    given = _normalize_code(code)
    with _lock:
        c = _code
        if c is None:
            raise PairingError("none", "Am Server ist gerade keine Kopplung offen. Bitte dort einen Code erzeugen.")
        if now >= c.expires:
            _code = None
            raise PairingError("expired", "Der Kopplungscode ist abgelaufen. Bitte am Server einen neuen erzeugen.")
        if c.failures >= MAX_CODE_FAILURES:
            raise PairingError("exhausted", "Zu viele falsche Codes. Bitte am Server einen neuen Code erzeugen.")
        if len(given) != CODE_DIGITS or not hmac.compare_digest(given, c.code):
            c.failures += 1
            if c.failures >= MAX_CODE_FAILURES:
                raise PairingError("exhausted", "Zu viele falsche Codes. Bitte am Server einen neuen Code erzeugen.")
            raise PairingError("invalid", "Der Kopplungscode stimmt nicht.")
        _code = None   # gilt für genau eine Kopplung


# --- Gekoppelte Agenten -------------------------------------------------------------

def _load() -> list[dict]:
    data = repo_settings.get(STORE_KEY, []) or []
    return [a for a in data if isinstance(a, dict) and a.get("id") and a.get("token_hash")]


def _save(agents: list[dict]) -> None:
    global _hash_index
    repo_settings.set(STORE_KEY, agents)
    _hash_index = None


def _index() -> dict[str, str]:
    global _hash_index
    if _hash_index is None:
        _hash_index = {a["token_hash"]: a["id"] for a in _load()}
    return _hash_index


def has_agents() -> bool:
    with _lock:
        return bool(_index())


def _public(a: dict) -> dict:
    seen = max(float(a.get("last_seen") or 0), _seen_cache.get(a["id"], 0.0)) or None
    return {"id": a["id"], "device_name": a.get("device_name") or "", "device_id": a.get("device_id"),
            "floor": a.get("floor"), "paired_at": a.get("paired_at"), "last_seen": seen,
            "agent_version": a.get("agent_version")}


def list_agents() -> list[dict]:
    with _lock:
        return [_public(a) for a in _load()]


def claim(code: str, device_name: str, device_id: Optional[str] = None, floor: Optional[str] = None,
          agent_version: Optional[str] = None, now: Optional[float] = None) -> tuple[dict, str]:
    """Koppelt einen Agenten. Liefert (Agent ohne Hash, Klartext-Token)."""
    now = time.time() if now is None else now
    name = (device_name or "").strip()[:80]
    if not name:
        raise ValueError("device_name fehlt")
    dev_id = (device_id or "").strip()[:80] or None
    with _lock:
        check_code(code, now)
        token = secrets.token_urlsafe(32)
        agents = _load()
        if dev_id:
            agents = [a for a in agents if a.get("device_id") != dev_id]
        if len(agents) >= MAX_AGENTS:
            agents = sorted(agents, key=lambda a: max(float(a.get("last_seen") or a.get("paired_at") or 0),
                                                      _seen_cache.get(a["id"], 0.0)))[1:]
        entry = {"id": secrets.token_hex(8), "device_name": name, "device_id": dev_id,
                 "floor": (floor or "").strip()[:20] or None, "paired_at": now, "last_seen": now,
                 "agent_version": (agent_version or "").strip()[:40] or None,
                 "token_hash": hash_token(token)}
        agents.append(entry)
        _save(agents)
        return _public(entry), token


def remove(agent_id: str) -> bool:
    with _lock:
        agents = _load()
        rest = [a for a in agents if a["id"] != agent_id]
        if len(rest) == len(agents):
            return False
        _save(rest)
        _seen_cache.pop(agent_id, None)
        _written.pop(agent_id, None)
        return True


def verify_token(token: str, now: Optional[float] = None) -> Optional[str]:
    """agent_id, wenn das Token zu einem gekoppelten Agenten gehört, sonst None."""
    if not token:
        return None
    h = hash_token(token)
    now = time.time() if now is None else now
    with _lock:
        idx = _index()
        agent_id = None
        for known, aid in idx.items():
            if hmac.compare_digest(known, h):
                agent_id = aid
        if agent_id is None:
            return None
        _seen_cache[agent_id] = now
        # Drossel am zuletzt geschriebenen Wert messen, nicht an der letzten Prüfung:
        # sonst würde bei Meldungen alle 10 s nie geschrieben (Codex-Review).
        if agent_id not in _written:
            stored = next((a for a in _load() if a["id"] == agent_id), None)
            _written[agent_id] = float((stored or {}).get("last_seen") or 0)
        if now - _written[agent_id] >= LAST_SEEN_WRITE_SECONDS:
            agents = _load()
            for a in agents:
                if a["id"] == agent_id:
                    a["last_seen"] = now
                    repo_settings.set(STORE_KEY, agents)
                    break
            _written[agent_id] = now
        return agent_id


# --- Adressen, unter denen Agenten den Server erreichen ---------------------------

def lan_addresses() -> list[str]:
    """IPv4-Adressen dieses PCs im Heimnetz (ohne Loopback/Link-Local)."""
    found: list[str] = []
    try:
        import ifaddr  # kommt mit zeroconf
        for adapter in ifaddr.get_adapters():
            for ip in adapter.ips:
                if isinstance(ip.ip, str) and not ip.ip.startswith(("127.", "169.254.")):
                    found.append(ip.ip)
    except Exception:  # noqa: BLE001 - ohne ifaddr: Adresse der Standardroute
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("192.0.2.1", 9))   # TEST-NET, es wird nichts gesendet
                found.append(s.getsockname()[0])
            finally:
                s.close()
        except OSError:
            pass
    out: list[str] = []
    for ip in found:
        if ip not in out and not ip.startswith("127."):
            out.append(ip)
    return out


def server_urls(bind: Optional[tuple[str, int]]) -> list[str]:
    """Adressen für die Eingabe am Agenten (nur bei LAN-Bindung)."""
    if not bind:
        return []
    host, port = bind
    if host in ("127.0.0.1", "::1", "localhost"):
        return []
    hosts = lan_addresses() if host in ("0.0.0.0", "::", "") else [host]
    return [f"http://{h}:{port}" for h in hosts]
