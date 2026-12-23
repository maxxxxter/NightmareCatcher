"""Ereignisse erzeugen: emit() statt direkter DB-Aufrufe.

    from nc.core.events import emit
    emit("unifi", "warning", "port_errors", "Port 3 an 'Switch EG': +12 Fehler",
         device_name="Switch EG", floor="EG", detail={"port_idx": 3},
         cooldown_key=("aa:bb", "port3"), cooldown=300)

- severity und category werden geprüft (ncommon.categories).
- Mit cooldown_key wird ein andauernder Zustand höchstens einmal je cooldown
  Sekunden gemeldet (Standard: Einstellung event_cooldown_seconds).
- Listener (add_listener) bekommen jedes gespeicherte Ereignis als dict, z. B.
  für Diagnose (P3) oder Benachrichtigungen (P5). Fehler im Listener werden
  geloggt und brechen emit() nicht ab.

emit() ist synchron (DB). In async-Code: `await asyncio.to_thread(emit, ...)`
oder gleich die ganze Auswertung in einen Thread legen.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Hashable, Optional

from ncommon.categories import CATEGORIES, SEVERITIES

from nc.db import repo_events

log = logging.getLogger("nc.events")

Listener = Callable[[dict], None]
_listeners: list[Listener] = []
_last_fired: dict[Hashable, float] = {}
_lock = threading.Lock()


class InvalidEvent(ValueError):
    pass


def validate(severity: str, category: str) -> None:
    if severity not in SEVERITIES:
        raise InvalidEvent(f"Unbekannte severity '{severity}' (erlaubt: {', '.join(SEVERITIES)})")
    if category not in CATEGORIES:
        raise InvalidEvent(f"Unbekannte Kategorie '{category}' - bitte in ncommon/categories.py anlegen")


def should_fire(key: Hashable, cooldown: float, now: Optional[float] = None) -> bool:
    """True, wenn für key seit cooldown Sekunden nichts gemeldet wurde (und merkt sich den Zeitpunkt)."""
    now = time.time() if now is None else now
    with _lock:
        last = _last_fired.get(key)
        if last is not None and now - last < cooldown:
            return False
        _last_fired[key] = now
        return True


def _default_cooldown() -> float:
    try:
        from nc.settings import store
        return float(store.get("event_cooldown_seconds"))
    except Exception:  # noqa: BLE001 - Settings evtl. noch nicht geladen
        return 300.0


def emit(source: str, severity: str, category: str, message: str, *,
         device_name: Optional[str] = None, floor: Optional[str] = None,
         detail: Optional[dict] = None, ts: Optional[float] = None,
         cooldown_key: Optional[Hashable] = None, cooldown: Optional[float] = None) -> Optional[int]:
    """Speichert ein Ereignis; gibt die ID zurück oder None, wenn der Cooldown griff."""
    validate(severity, category)
    ts = time.time() if ts is None else ts
    if cooldown_key is not None:
        cd = _default_cooldown() if cooldown is None else cooldown
        if not should_fire((category, cooldown_key), cd):
            return None
    event_id = repo_events.insert(ts, source, severity, category, device_name, floor, message, detail)
    event = {"id": event_id, "ts": ts, "source": source, "severity": severity, "category": category,
             "device_name": device_name, "floor": floor, "message": message, "detail": detail}
    for fn in list(_listeners):
        try:
            fn(event)
        except Exception:  # noqa: BLE001
            log.exception("Ereignis-Listener %r fehlgeschlagen", fn)
    return event_id


def add_listener(fn: Listener) -> Listener:
    """Registriert einen Listener (auch als Decorator nutzbar). Doppelte werden ignoriert."""
    key = (getattr(fn, "__module__", None), getattr(fn, "__qualname__", None))
    for existing in list(_listeners):
        if (getattr(existing, "__module__", None), getattr(existing, "__qualname__", None)) == key:
            _listeners.remove(existing)
    _listeners.append(fn)
    return fn


def remove_listener(fn: Listener) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


def reset() -> None:
    """Für Tests: Cooldowns leeren. Listener bleiben (sie registrieren sich beim Import)."""
    with _lock:
        _last_fired.clear()


def clear_listeners() -> None:
    _listeners.clear()
