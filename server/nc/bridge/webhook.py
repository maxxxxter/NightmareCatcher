"""F9: Webhook des Speed-Monitors verarbeiten.

Der Speed-Monitor schickt bei Ausfällen, Umschaltungen und Alarmen::

    {"title": "...", "message": "...", "wan": "WAN1", "level": "warning",
     "content": {...}, "source": "udm-wan-speed-monitor"}

Daraus wird
- ein Ereignis ``bridge_alert`` (Quelle ``bridge``, Bereich Internet-Kontext),
- falls Titel/Text eindeutig einen Ausfall oder dessen Ende nennen, ein Eintrag
  in ``wan_context`` mit ``source="webhook"`` und ``up`` = False/True.

Token-Prüfung macht ``nc/api/bridge.py``.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from nc.core.events import emit
from nc.db import repo_wan_context

SPEED_MONITOR_SOURCE = "udm-wan-speed-monitor"
RETRY_COOLDOWN_S = 60          # gleiche Meldung (WAN + Titel) höchstens einmal je Minute

_LEVELS = {
    "critical": "critical", "crit": "critical", "error": "critical", "err": "critical",
    "alarm": "critical", "alert": "critical", "fatal": "critical", "down": "critical",
    "warning": "warning", "warn": "warning",
    "info": "info", "ok": "info", "success": "info", "recovery": "info", "resolved": "info",
    "notice": "info", "debug": "info",
}

# Wörter, an denen ein Ausfall bzw. dessen Ende erkannt wird (Deutsch und Englisch).
_RECOVERED = re.compile(
    r"\b(wieder (online|da|erreichbar|verbunden|aktiv|oben)|zurück|behoben|beendet|"
    r"restored|recovered|back (up|online)|resolved|is up)\b", re.IGNORECASE)
_DOWN = re.compile(
    r"\b(ausfall|ausgefallen|offline|getrennt|unterbrochen|nicht erreichbar|keine verbindung|"
    r"down|outage|disconnected|unreachable)\b", re.IGNORECASE)


def map_level(level: Optional[str]) -> str:
    return _LEVELS.get(str(level or "").strip().lower(), "info")


def detect_up(title: str, message: str, content: Any) -> Optional[bool]:
    """WAN-Status aus der Meldung ableiten. None = nicht eindeutig."""
    if isinstance(content, dict):
        for key in ("up", "wan_up", "online"):
            v = content.get(key)
            if isinstance(v, bool):
                return v
            if isinstance(v, (int, float)) and v in (0, 1):
                return bool(v)
    text = f"{title} {message}"
    if _RECOVERED.search(text):
        return True
    if _DOWN.search(text):
        return False
    return None


def _short(v: Any, limit: int) -> str:
    return str(v or "").strip()[:limit]


def handle(payload: dict, ts: Optional[float] = None) -> dict:
    """Webhook verarbeiten. Gibt {event_id, severity, up} zurück (event_id None = Cooldown)."""
    title = _short(payload.get("title"), 120)
    message = _short(payload.get("message"), 400)
    wan = _short(payload.get("wan"), 40) or None
    content = payload.get("content")
    severity = map_level(payload.get("level"))

    head = title or message or "Meldung"
    text = f"Speed-Monitor{f' ({wan})' if wan else ''}: {head}"
    if title and message and message != title:
        text += f" - {message}"
    text = text[:300]

    detail = {
        "title": title, "message": message, "wan": wan, "level": payload.get("level"),
        "source": _short(payload.get("source"), 60) or None,
        "content": content if isinstance(content, (dict, list, str, int, float, bool)) else None,
    }
    up = detect_up(title, message, content)
    if up is not None:
        repo_wan_context.insert("webhook", ts=ts, up=up)
    event_id = emit("bridge", severity, "bridge_alert", text, detail=detail, ts=ts,
                    cooldown_key=("webhook", wan, head), cooldown=RETRY_COOLDOWN_S)
    return {"event_id": event_id, "severity": severity, "up": up}
