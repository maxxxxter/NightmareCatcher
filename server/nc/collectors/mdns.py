"""mDNS-Ankündigung des Servers (Konzept 2.1 Regel 3, Paket P13).

Mit eingeschaltetem Server-Modul und LAN-Bindung meldet sich der Server im
Heimnetz als ``_nmcatcher._tcp.local.``, damit Agenten ihn beim Koppeln
von selbst finden (``agent/pairing.py``). In Stufe 1 (nur 127.0.0.1) und mit
ausgeschaltetem Schalter ``agent_mdns_enabled`` wird nichts angekündigt.

Außerdem sucht eine App in Stufe 1 alle paar Minuten nach einem Server im
Heimnetz (Regel 1, P17). Findet sie einen, zeigt die Oberfläche einen Hinweis
mit „Anschließen“ (Rollenwechsel). Umgeschaltet wird nur nach Bestätigung.

TXT-Einträge: ``app=NightmareCatcher``, ``version``, ``pairing_api``, ``name``
(Rechnername), ``path=/``.

Die Bibliothek ``zeroconf`` ist optional: fehlt sie, bleibt der Loop still und
``status()`` sagt es; Agenten koppeln dann über die eingegebene Adresse.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from typing import Callable, Optional

from ncommon.version import APP_VERSION

from nc.core import capabilities, pairing
from nc.core.registry import register_loop
from nc.settings import store as settings

log = logging.getLogger("nc.mdns")

SERVICE_TYPE = "_nmcatcher._tcp.local."
RECHECK_SECONDS = 15

_state: dict = {"active": False, "detail": None, "announced": None}


def _zeroconf_available() -> bool:
    try:
        import zeroconf  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def status() -> dict:
    enabled = bool(settings.get("agent_mdns_enabled")) and capabilities.stage() == capabilities.STAGE_SERVER
    return {"enabled": enabled, "active": bool(_state["active"]), "available": _zeroconf_available(),
            "detail": _state["detail"]}


def wanted() -> Optional[tuple[str, int, list[str]]]:
    """(Instanzname, Port, Adressen), wenn angekündigt werden soll, sonst None."""
    if capabilities.stage() != capabilities.STAGE_SERVER or not settings.get("agent_mdns_enabled"):
        return None
    bind = capabilities.current_bind()
    if not bind:
        return None
    host, port = bind
    if host in ("127.0.0.1", "::1", "localhost"):
        return None
    addrs = pairing.lan_addresses() if host in ("0.0.0.0", "::", "") else [host]
    addrs = [a for a in addrs if ":" not in a]
    if not addrs:
        return None
    name = pairing.server_name()
    return name, int(port), sorted(addrs)


def _service_info(name: str, port: int, addrs: list[str]):
    from zeroconf import ServiceInfo
    label = f"NightmareCatcher {name}"[:63]
    host = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in name)[:50] or "nightmarecatcher"
    return ServiceInfo(
        SERVICE_TYPE, f"{label}.{SERVICE_TYPE}",
        addresses=[socket.inet_aton(a) for a in addrs], port=port,
        properties={"app": "NightmareCatcher", "version": APP_VERSION, "pairing_api": "1",
                    "name": name, "path": "/"},
        server=f"{host}.local.")


class Announcer:
    """Hält die Ankündigung passend zum gewünschten Zustand (testbar mit Fake-Fabrik)."""

    def __init__(self, factory: Optional[Callable[[], object]] = None):
        self._factory = factory
        self._zc = None
        self._info = None
        self._current: Optional[tuple] = None

    def _make(self):
        if self._factory is not None:
            return self._factory()
        from zeroconf.asyncio import AsyncZeroconf
        return AsyncZeroconf()

    async def sync(self, want: Optional[tuple]) -> None:
        if want == self._current:
            return
        await self.stop()
        if want is None:
            return
        name, port, addrs = want
        self._zc = self._make()
        self._info = _service_info(name, port, addrs)
        await self._zc.async_register_service(self._info, allow_name_change=True)
        self._current = want
        _state.update(active=True, detail=f"{SERVICE_TYPE} auf {', '.join(addrs)}:{port}", announced=want)
        log.info("mDNS: angekündigt als %s (%s:%d)", self._info.name, ", ".join(addrs), port)

    async def stop(self) -> None:
        zc, info = self._zc, self._info
        self._zc = self._info = None
        self._current = None
        _state.update(active=False, announced=None)
        if zc is None:
            return
        try:
            if info is not None:
                await zc.async_unregister_service(info)
        except Exception:  # noqa: BLE001
            log.debug("mDNS: Abmelden fehlgeschlagen", exc_info=True)
        try:
            await zc.async_close()
        except Exception:  # noqa: BLE001
            pass


@register_loop("mdns_announce")
async def mdns_loop() -> None:
    if not _zeroconf_available():
        _state["detail"] = "Bibliothek zeroconf fehlt: Agenten koppeln über die Adresse."
        while True:
            await asyncio.sleep(3600)
    announcer = Announcer()
    try:
        while True:
            try:
                await announcer.sync(wanted())
                if not _state["active"]:
                    _state["detail"] = None
            except Exception as e:  # noqa: BLE001 - z. B. kein Netz: später erneut
                _state["detail"] = f"Ankündigung fehlgeschlagen: {e}"
                await announcer.stop()
                log.warning("mDNS: %s", e)
            await asyncio.sleep(RECHECK_SECONDS)
    finally:
        await announcer.stop()


# --- Server im Heimnetz suchen (Stufe 1, Regel 1) ---------------------------------

def _discovery_interval() -> float:
    try:   # nur für Tests verkürzbar
        return max(5.0, float(os.environ.get("NC_SERVER_DISCOVERY_SECONDS", "300")))
    except ValueError:
        return 300.0


DISCOVERY_FIRST_DELAY_S = 5.0
_found: dict = {"servers": [], "ts": None}


def _searching_wanted() -> bool:
    """Nur in Stufe 1 und solange dieser PC selbst auswertet (als Agent ruht der Loop
    ohnehin über die Loop-Aufsicht)."""
    from nc.core import role
    return capabilities.stage() == capabilities.STAGE_LOCAL and role.current() == role.ROLE_STANDALONE


def remember_found(entries: list[dict]) -> list[dict]:
    """Merkt sich gefundene Server (auch aus der Suche im Rollenwechsel-Formular)."""
    servers = [{"name": str(e.get("name") or ""), "url": str(e["url"]), "version": str(e.get("version") or "")}
               for e in entries if e.get("url")]
    _found.update(servers=servers, ts=time.time())
    return servers


def found_servers() -> list[dict]:
    """Zuletzt gefundene Heimnetz-Server; leer außerhalb von Stufe 1 / als Agent."""
    try:
        if not _searching_wanted():
            return []
    except Exception:  # noqa: BLE001 - DB noch nicht offen
        return []
    return list(_found["servers"])


@register_loop("server_discovery")
async def discovery_loop() -> None:
    if not _zeroconf_available():
        while True:
            await asyncio.sleep(3600)
    from ncommon.discovery import discover
    await asyncio.sleep(DISCOVERY_FIRST_DELAY_S)
    while True:
        try:
            if _searching_wanted():
                remember_found(await asyncio.to_thread(discover, 3.0))
            else:
                _found.update(servers=[], ts=None)
        except Exception as e:  # noqa: BLE001 - kein Netz o. Ä.: beim nächsten Mal
            log.debug("mDNS-Suche: %s", e)
        await asyncio.sleep(_discovery_interval())


def reset() -> None:
    _state.update(active=False, detail=None, announced=None)
    _found.update(servers=[], ts=None)
