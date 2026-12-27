"""Hintergrund-Loop für den Rollenwechsel (P14): Historie hochladen und Rolle durchsetzen.

- Setzt beim Import den Torwächter der Loop-Aufsicht (``core.registry.set_loop_gate``)
  auf ``core.role.loop_allowed``: Ist dieser PC Agent eines anderen Servers, ruhen
  UniFi-Abfrage (Regel 1), eigene Messung, Dauerping, Diagnose, Benachrichtigungen
  und Brücke.
- Lädt die Historie hoch, solange die Rolle ``agent`` ist und das Hochladen noch
  aussteht. Fehlversuche mit wachsender Pause (1 min bis 30 min); ein dauerhafter
  Fehler (falsches Token, Ziel ohne Server-Modul) wartet auf „Erneut versuchen“
  oder einen neuen Wechsel.
"""
from __future__ import annotations

import asyncio
import logging
import threading

from nc.core import registry, role
from nc.core.registry import register_loop

log = logging.getLogger("nc.collectors.history_upload")

IDLE_CHECK_S = 5.0
RETRY_MIN_S = 60.0
RETRY_MAX_S = 1800.0

registry.set_loop_gate(role.loop_allowed)


async def _wait(seconds: float) -> None:
    """Wartet ``seconds`` oder bis ``role.wake_uploader()`` aufgerufen wird."""
    ev = role.uploader_event()
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while not ev.is_set() and loop.time() < end:
        await asyncio.sleep(min(1.0, max(0.0, end - loop.time())))
    ev.clear()


@register_loop("history_upload")
async def history_upload_loop() -> None:
    from nc.migration import uploader
    delay = RETRY_MIN_S
    # Abgebrochener Lauf (Neustart mitten im Hochladen): wieder als ausstehend führen.
    if role.get("upload_state") == "running":
        role.set_values(upload_state="pending")
    while True:
        if not role.is_agent() or role.get("upload_state") not in ("pending",):
            delay = RETRY_MIN_S
            await _wait(IDLE_CHECK_S)
            continue
        if role.get("upload_upto") is None and not role.producers_quiet():
            await _wait(1.0)   # erst wenn Messung, UniFi usw. wirklich ruhen, den Stand festhalten
            continue
        stop = threading.Event()
        try:
            done = await asyncio.to_thread(uploader.attempt, stop.is_set)
        except asyncio.CancelledError:
            stop.set()   # Beenden: laufenden Versuch nach dem aktuellen Stapel abbrechen
            raise
        if done:
            delay = RETRY_MIN_S
            continue
        await _wait(delay)
        delay = min(delay * 2, RETRY_MAX_S)
