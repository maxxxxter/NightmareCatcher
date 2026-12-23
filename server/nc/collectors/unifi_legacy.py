"""Kompatibilität: Die v1.4-UniFi-Abfrage ist in P2 auf einzelne Module verteilt.

- ``unifi_poll``      Loop ``unifi_poll`` mit Hybrid-Adapter (``nc/unifi/adapter.py``)
- ``unifi_devices``   Inventar, Umbenennung, Etagen, offline
- ``unifi_ports``     Port-Fehler, Link getrennt, Link-Geschwindigkeit gefallen
- ``unifi_wifi``      Funk-Zufriedenheit, Kanalauslastung, Roaming
- ``unifi_gateway``   Gateway-Last, WAN-Grundabfrage
- ``controller_log``  Controller-Log und Alarme
- ``unifi_clients``   Clients, WLAN-Werte je Client, Netzplan, neue Geräte
- ``lan_throughput``  interner Durchsatz (Tachos)

Dieses Modul registriert **keinen** Loop mehr und reicht nur die alten Namen weiter,
damit ``tests/core`` und ``tests/conftest.py`` (Basis) unverändert laufen. Es kann
entfallen, sobald die Basis ihre Tests auf die neuen Module umstellt.
"""
from __future__ import annotations

from nc.collectors import (controller_log, lan_throughput, unifi_clients, unifi_devices, unifi_poll,
                           unifi_ports, unifi_wifi)
from nc.collectors.controller_log import LOG_KEYWORDS, WIFI_LOG_HINTS, scan_controller_logs  # noqa: F401
from nc.collectors.unifi_devices import handle_rename, process_devices  # noqa: F401
from nc.collectors.unifi_gateway import check_gateway, check_health  # noqa: F401
from nc.collectors.unifi_wifi import ROAM_PINGPONG_COUNT, ROAM_PINGPONG_WINDOW, check_roaming  # noqa: F401

GATEWAY_TYPES = ("ugw", "udm", "uxg")


def reset() -> None:
    """Setzt den Zustand aller UniFi-Collectors zurück (Tests)."""
    for mod in (controller_log, lan_throughput, unifi_clients, unifi_devices, unifi_poll, unifi_ports, unifi_wifi):
        mod.reset()
