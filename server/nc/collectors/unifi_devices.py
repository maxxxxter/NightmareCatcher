"""Geräte-Inventar (F6): Namen und Umbenennungen, Etagen-Automatik, Status offline,
und Verteilung an die Detektoren für Ports, Gateway und WLAN-Funk."""
from __future__ import annotations

import logging
from typing import Optional

from ncommon.floors import guess_floor

from nc.collectors import ap_names, unifi_gateway, unifi_ports, unifi_wifi
from nc.collectors._util import GATEWAY_TYPES, infra_ports
from nc.core.events import emit
from nc.db import repo_unifi

log = logging.getLogger("nc.collectors.unifi")

_last_device_names: dict[str, str] = {}
_ap_macs: set[str] = set()
_device_names_loaded = False


def reset() -> None:
    global _device_names_loaded
    _last_device_names.clear()
    _ap_macs.clear()
    ap_names.reset()
    unifi_gateway.reset()
    _device_names_loaded = False


def device_names() -> dict[str, str]:
    return dict(_last_device_names)


def ap_macs() -> set[str]:
    """Geräte-MACs der Access Points aus dem letzten Abruf (für die Namens-Auflösung)."""
    return set(_ap_macs)


def handle_rename(mac: str, old_name: str, new_name: str, floor_entries: dict, now: float) -> None:
    """Umbenennung im Controller übernehmen; automatische Stockwerk-Zuordnung nachziehen."""
    entry = floor_entries.get(mac)
    floor_note = ""
    if entry and entry.get("source") == "auto":
        guessed = guess_floor(new_name)
        if guessed and guessed != entry.get("floor"):
            repo_unifi.set_floor(mac, guessed, source="auto")
            entry["floor"] = guessed
            floor_note = f" - Stockwerk-Zuordnung automatisch auf {guessed} aktualisiert"
    emit("unifi", "info", "device_renamed", f"Gerät umbenannt: '{old_name}' → '{new_name}'{floor_note}",
         device_name=new_name, floor=(entry or {}).get("floor") or None,
         detail={"mac": mac, "old_name": old_name}, ts=now)
    log.info("UniFi-Gerät umbenannt: '%s' -> '%s'%s", old_name, new_name, floor_note)


def floor_of(mac: str, floor_entries: dict) -> Optional[str]:
    return (floor_entries.get(mac) or {}).get("floor") or None


def process_devices(devices: list[dict], s: dict, now: float) -> None:
    """Auswertung der Geräteliste (synchron, läuft im Thread)."""
    global _device_names_loaded
    floor_entries = repo_unifi.floor_entries()
    if not _device_names_loaded:
        # Bekannte Namen aus der DB, damit Umbenennungen auch nach Neustart erkannt werden.
        _last_device_names.update(repo_unifi.latest_names())
        _device_names_loaded = True
    unifi_gateway.prime_from_db(GATEWAY_TYPES)  # letzte Uptime, bevor upsert_device sie überschreibt
    infra = infra_ports(devices)
    ap_names.learn(devices)
    _ap_macs.clear()
    _ap_macs.update(str(d["mac"]).lower() for d in devices if d.get("type") == "uap" and d.get("mac"))

    for dev in devices:
        mac = dev.get("mac", "unknown")
        name = dev.get("name") or dev.get("model") or mac
        dtype = dev.get("type")
        dev_state = dev.get("state")

        old_name = _last_device_names.get(mac)
        if old_name is not None and old_name != name:
            handle_rename(mac, old_name, name, floor_entries, now)
        _last_device_names[mac] = name

        entry = floor_entries.get(mac)
        if entry is None:
            guessed = guess_floor(name)
            if guessed:
                repo_unifi.set_floor(mac, guessed, source="auto")
                entry = floor_entries[mac] = {"floor": guessed, "source": "auto"}
        floor = (entry or {}).get("floor") or None

        repo_unifi.upsert_device(now, mac, name, dtype, dev_state, dev)

        if s["monitor_ports"]:
            if dev_state is not None and dev_state != 1:
                emit("unifi", "critical", "device_offline",
                     f"UniFi-Gerät '{name}' ist nicht im Status 'online' (state={dev_state})",
                     device_name=name, floor=floor, detail={"state": dev_state}, ts=now,
                     cooldown_key=(mac, "device_offline"), cooldown=s["event_cooldown_seconds"])
            unifi_ports.check_ports(dev, name, mac, floor, s, now, infra)
        if dtype in GATEWAY_TYPES:
            unifi_gateway.check_gateway(dev, s, now, floor, alerts=s["monitor_gateway"])
        if dtype == "uap" and s["monitor_wifi"]:
            unifi_wifi.check_radios(dev, name, mac, floor, s, now)
