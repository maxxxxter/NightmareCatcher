"""Selbst-Registrierung von Routern, Hintergrund-Loops und Start-/Stopp-Hooks.

Pakete ändern app.py nicht. Stattdessen:

    from fastapi import APIRouter
    from nc.core.registry import register_loop, register_router

    router = APIRouter()
    register_router(router)

    @register_loop("bridge_prometheus")
    async def poll_prometheus() -> None:
        while True:
            ...

app.py importiert beim Start alle Module der Paketordner (api, collectors,
unifi, diagnosis, bridge, notify) und bindet alles Registrierte ein. Loops
laufen unter Aufsicht: stürzt einer ab, wird das geloggt und er startet mit
wachsender Pause (5 s bis 5 min) neu.
"""
from __future__ import annotations

import asyncio
import logging
import time
import traceback
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from fastapi import APIRouter

log = logging.getLogger("nc.registry")

LoopFn = Callable[[], Awaitable[None]]
HookFn = Callable[[], Awaitable[None]]


@dataclass
class LoopInfo:
    name: str
    fn: LoopFn
    module: str
    restarts: int = 0
    running: bool = False
    last_error: Optional[str] = None
    last_error_ts: Optional[float] = None
    started_ts: Optional[float] = None
    paused: bool = False


@dataclass
class _Registry:
    routers: dict[str, APIRouter] = field(default_factory=dict)
    loops: dict[str, LoopInfo] = field(default_factory=dict)
    startup: dict[str, HookFn] = field(default_factory=dict)
    shutdown: dict[str, HookFn] = field(default_factory=dict)


REGISTRY = _Registry()


def _key(obj, name: Optional[str] = None) -> str:
    return f"{getattr(obj, '__module__', '?')}:{name or getattr(obj, '__qualname__', id(obj))}"


def register_router(router: APIRouter, name: Optional[str] = None) -> APIRouter:
    """Router zur App hinzufügen. Mehrfaches Importieren (Reload) ersetzt den
    Eintrag statt ihn zu verdoppeln."""
    import inspect
    frame = inspect.currentframe().f_back
    module = frame.f_globals.get("__name__", "?") if frame else "?"
    REGISTRY.routers[f"{module}:{name or 'router'}"] = router
    return router


def register_loop(name: str) -> Callable[[LoopFn], LoopFn]:
    """Decorator für einen Hintergrund-Loop (async, läuft endlos)."""
    def deco(fn: LoopFn) -> LoopFn:
        REGISTRY.loops[name] = LoopInfo(name=name, fn=fn, module=fn.__module__)
        return fn
    return deco


def register_startup(fn: HookFn) -> HookFn:
    REGISTRY.startup[_key(fn)] = fn
    return fn


def register_shutdown(fn: HookFn) -> HookFn:
    REGISTRY.shutdown[_key(fn)] = fn
    return fn


# Torwächter für Loops (P14, Rollenwechsel): liefert False, solange ein Loop ruhen
# soll (z. B. UniFi-Abfrage, wenn dieser PC Agent eines anderen Servers ist).
LoopGate = Callable[[str], bool]
_gate: Optional[LoopGate] = None
GATE_CHECK_S = 2.0


def set_loop_gate(fn: Optional[LoopGate]) -> None:
    global _gate
    _gate = fn


def _allowed(name: str) -> bool:
    gate = _gate
    if gate is None:
        return True
    try:
        return bool(gate(name))
    except Exception:  # noqa: BLE001 - im Zweifel laufen lassen
        log.exception("Torwächter für Loop '%s' fehlgeschlagen", name)
        return True


async def _run_gated(info: LoopInfo) -> None:
    """Führt den Loop aus und bricht ihn ab, sobald der Torwächter ihn ruhen lässt.
    Endet normal (ohne Fehler), wenn er wegen des Torwächters abgebrochen wurde."""
    task = asyncio.ensure_future(info.fn())
    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=GATE_CHECK_S)
            if done:
                break
            if not _allowed(info.name):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                return
        await task
    finally:
        if not task.done():
            # Beenden der App: Kind-Loop abbrechen und auf sein Aufräumen warten, damit
            # Shutdown-Hooks erst danach laufen (z. B. local_measure wartet auf seinen Thread).
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def supervise(info: LoopInfo, min_backoff: float = 5.0, max_backoff: float = 300.0) -> None:
    """Startet den Loop und startet ihn nach Absturz oder unerwartetem Ende neu.
    Lässt der Torwächter (:func:`set_loop_gate`) den Loop ruhen, wird er beendet
    und erst wieder gestartet, wenn er erneut laufen darf."""
    backoff = min_backoff
    while True:
        if not _allowed(info.name):
            if not info.paused:
                log.info("Loop '%s' ruht (Rolle dieser Instanz)", info.name)
            info.paused, info.running = True, False
            await asyncio.sleep(GATE_CHECK_S)
            continue
        if info.paused:
            log.info("Loop '%s' läuft wieder", info.name)
            info.paused = False
            backoff = min_backoff
        info.running = True
        info.started_ts = time.time()
        try:
            await _run_gated(info)
            if not _allowed(info.name):
                info.running = False
                continue
            log.warning("Loop '%s' hat sich beendet - Neustart in %.0f s", info.name, backoff)
            info.last_error = "Loop unerwartet beendet"
        except asyncio.CancelledError:
            info.running = False
            raise
        except Exception as e:  # noqa: BLE001 - jeder Absturz soll geloggt werden
            info.last_error = f"{type(e).__name__}: {e}"
            log.error("Loop '%s' abgestürzt - Neustart in %.0f s\n%s",
                      info.name, backoff, traceback.format_exc())
        info.running = False
        info.restarts += 1
        info.last_error_ts = time.time()
        # Lief der Loop lange stabil, beginnt die Pause wieder klein.
        if info.started_ts and time.time() - info.started_ts > max_backoff:
            backoff = min_backoff
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, max_backoff)


def loop_status() -> list[dict]:
    return [
        {"name": i.name, "module": i.module, "running": i.running, "paused": i.paused, "restarts": i.restarts,
         "last_error": i.last_error, "last_error_ts": i.last_error_ts}
        for i in REGISTRY.loops.values()
    ]
