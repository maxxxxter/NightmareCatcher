"""Hybrid-Adapter (F4): holt in einem Abruf alles, was die Collectors brauchen.

Quellen und Rangfolge
- **Alte API** (Nur-Lese-Konto, ``stat/device``, ``stat/sta``, ``stat/health``,
  ``stat/event``, ``list/alarm``): liefert alles in einem Rutsch, auch Raten je
  Port, WLAN-Werte, Controller-Log und Alarme. Sie ist die Hauptquelle, sobald sie
  funktioniert.
- **Integration API** (API-Key): Inventar, Status, CPU/RAM, Uplink-Raten, Clients.
  Sie springt ein, wenn kein Konto eingetragen ist oder die alte API ausfällt
  (Login abgelehnt, Rate-Limit, nicht erreichbar). WLAN-Werte, Events, Alarme und
  Raten je Port gibt es dann nicht.
- Ist beides nicht nutzbar, ist ``source == "none"`` und ``error`` erklärt warum.

Das Ergebnis (:class:`Snapshot`) ist immer im Format der alten API (siehe
``normalize.py``).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Optional

from nc.unifi import normalize

log = logging.getLogger("nc.unifi.adapter")

# Statistik je Gerät der Integration API höchstens so viele Abrufe gleichzeitig
STATS_CONCURRENCY = 4


@dataclass
class Snapshot:
    source: str = "none"                       # legacy | integration | none
    devices: list[dict] = field(default_factory=list)
    clients: Optional[list[dict]] = None       # None = nicht abgefragt / fehlgeschlagen
    health: Optional[list[dict]] = None
    events: Optional[list[dict]] = None
    alarms: Optional[list[dict]] = None
    error: str = ""
    errors: dict[str, str] = field(default_factory=dict)


async def _legacy(client, s: dict, snap: Snapshot) -> None:
    snap.devices = await client.get_devices()
    snap.source = "legacy"
    try:
        snap.health = await client.get_health()
    except Exception as e:  # noqa: BLE001
        snap.errors["health"] = str(e)
    if s.get("monitor_controller_logs", True):
        try:
            snap.events = await client.get_events(limit=100)
            snap.alarms = await client.get_alarms()
        except Exception as e:  # noqa: BLE001
            snap.errors["logs"] = str(e)
    try:
        snap.clients = await client.get_clients()
    except Exception as e:  # noqa: BLE001
        snap.errors["clients"] = str(e)


async def _integration(client, snap: Snapshot) -> None:
    raw = await client.get_devices()
    sem = asyncio.Semaphore(STATS_CONCURRENCY)

    async def enrich(dev: dict) -> tuple[dict, dict, dict]:
        dev_id = dev.get("id")
        detail: dict = {}
        stats: dict = {}
        if dev_id:
            async with sem:
                try:
                    detail = await client.get_device(str(dev_id))
                except Exception as e:  # noqa: BLE001
                    log.debug("Integration: Detail %s fehlgeschlagen: %s", dev_id, e)
                try:
                    stats = await client.get_device_stats(str(dev_id))
                except Exception as e:  # noqa: BLE001
                    log.debug("Integration: Statistik %s fehlgeschlagen: %s", dev_id, e)
        return dev, detail, stats

    enriched = await asyncio.gather(*(enrich(d) for d in raw))
    id_to_mac = {str(d.get("id")): normalize.norm_mac(d.get("macAddress") or d.get("mac")) or str(d.get("id"))
                 for d in raw if d.get("id")}
    snap.devices = [normalize.device_from_integration(d, det, st, id_to_mac) for d, det, st in enriched]
    snap.source = "integration"
    id_to_device = {str(d["_id"]): d for d in snap.devices if d.get("_id")}
    try:
        snap.clients = [normalize.client_from_integration(c, id_to_device) for c in await client.get_clients()]
        snap.clients = [c for c in snap.clients if c.get("mac")]
    except Exception as e:  # noqa: BLE001
        snap.errors["clients"] = str(e)


async def fetch(s: dict, legacy_client=None, integration_client=None) -> Snapshot:
    """Ein Abruf über die beste verfügbare Quelle. Wirft nie; Fehler stehen im Snapshot."""
    snap = Snapshot()
    if legacy_client is not None:
        try:
            await _legacy(legacy_client, s, snap)
            return snap
        except Exception as e:  # noqa: BLE001
            snap.errors["legacy"] = str(e)
            snap.devices, snap.source = [], "none"
            snap.health = snap.events = snap.alarms = snap.clients = None
    if integration_client is not None:
        try:
            await _integration(integration_client, snap)
            if "legacy" in snap.errors:
                log.info("Alte UniFi-API nicht nutzbar (%s) - Rückfall auf Integration API", snap.errors["legacy"])
            return snap
        except Exception as e:  # noqa: BLE001
            snap.errors["integration"] = str(e)
            snap.devices, snap.source, snap.clients = [], "none", None
    parts = [f"{k}: {v}" for k, v in snap.errors.items() if k in ("legacy", "integration")]
    snap.error = "; ".join(parts) or "UniFi nicht eingerichtet"
    return snap
