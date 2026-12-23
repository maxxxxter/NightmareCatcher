"""Haupt-Loop der UniFi-Abfrage (P2): ein Abruf über den Hybrid-Adapter, dann alle
Detektoren nacheinander. Ein fehlerhafter Detektor stoppt die anderen nicht.

Zustand für Oberfläche/Diagnose: ``STATUS`` (Quelle, letzter Erfolg, Fehler).
"""
from __future__ import annotations

import asyncio
import logging
import time

from nc.collectors import controller_log, lan_throughput, unifi_clients, unifi_devices, unifi_gateway, unifi_wifi
from nc.core.registry import register_loop
from nc.db import repo_unifi
from nc.settings import store as settings
from nc.unifi import adapter
from nc.unifi.session import ensure_client, ensure_integration

log = logging.getLogger("nc.collectors.unifi")

STATUS: dict = {"source": "none", "ts": None, "ok_ts": None, "error": "", "errors": {}}


def reset() -> None:
    STATUS.update({"source": "none", "ts": None, "ok_ts": None, "error": "", "errors": {}})


def _step(name: str, fn, *args) -> None:
    try:
        fn(*args)
    except Exception:  # noqa: BLE001
        log.exception("UniFi-Auswertung '%s' fehlgeschlagen", name)


def process_snapshot(snap: adapter.Snapshot, s: dict, now: float) -> None:
    """Alle Auswertungen eines Abrufs (synchron, läuft im Thread)."""
    STATUS.update({"source": snap.source, "ts": now, "error": snap.error, "errors": dict(snap.errors)})
    if snap.source == "none":
        return
    STATUS["ok_ts"] = now
    _step("devices", unifi_devices.process_devices, snap.devices, s, now)
    if snap.health is not None:
        _step("health", unifi_gateway.check_health, snap.health, s, now, s["monitor_wan"])
    if s["monitor_controller_logs"] and (snap.events is not None or snap.alarms is not None):
        _step("logs", controller_log.scan_controller_logs, snap.events or [], snap.alarms or [], now,
              s["monitor_wifi"])
    names = unifi_devices.device_names()
    if snap.clients is not None:
        _step("clients", unifi_clients.process_clients, snap.clients, names, s, now)
        if s["monitor_wifi"]:
            _step("roaming", unifi_wifi.check_roaming, snap.clients, names, s, now, unifi_devices.ap_macs())
    _step("topology", unifi_clients.update_topology, snap.devices, snap.clients, now)
    _step("lan_throughput", lan_throughput.process, snap.devices, s, now, snap.source, repo_unifi.floor_map())


async def poll_once(s: dict, legacy_client=None, integration_client=None) -> adapter.Snapshot:
    snap = await adapter.fetch(s, legacy_client, integration_client)
    await asyncio.to_thread(process_snapshot, snap, s, time.time())
    return snap


@register_loop("unifi_poll")
async def unifi_poll_loop() -> None:
    last_error = ""
    while True:
        s = settings.get_all(mask_secrets=False)
        legacy = await ensure_client(s)
        integration = await ensure_integration(s)
        if legacy is None and integration is None:
            STATUS.update({"source": "none", "ts": time.time(), "error": "UniFi nicht eingerichtet", "errors": {}})
            await asyncio.sleep(5)
            continue
        snap = await poll_once(s, legacy, integration)
        if snap.error and snap.error != last_error:
            log.warning("UniFi-Abfrage fehlgeschlagen: %s", snap.error)
        last_error = snap.error
        await asyncio.sleep(s["unifi_poll_interval_seconds"])
