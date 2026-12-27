"""Hintergrund-Abfragen. Jedes Modul registriert seine Loops mit @register_loop.

UniFi (P2): ``unifi_poll`` (Loop mit Hybrid-Adapter), ``unifi_devices`` (Inventar,
Umbenennung, Etagen, offline), ``unifi_ports`` (Port-Fehler, Link getrennt,
Link-Geschwindigkeit), ``unifi_wifi`` (Funk, Kanalauslastung, Roaming),
``ap_names`` (AP-Name zu MAC/BSSID), ``unifi_gateway`` (Gateway-Last, WAN-Grundabfrage),
``controller_log`` (Log und Alarme), ``unifi_clients`` (Clients, Netzplan, neue Geräte),
``lan_throughput`` (interner Durchsatz). Dazu ``ping`` (Dauerping, Geräte-Wächter) und
``local_measure`` (Messung an diesem PC mit dem Agent-Messkern, P12).
"""


def reset_all() -> None:
    """Setzt den Speicher-Zustand aller UniFi-Collectors zurück (Tests)."""
    from nc.collectors import (ap_names, controller_log, lan_throughput, unifi_clients, unifi_devices,
                               unifi_poll, unifi_ports, unifi_wifi)
    for mod in (ap_names, controller_log, lan_throughput, unifi_clients, unifi_devices, unifi_poll,
                unifi_ports, unifi_wifi):
        mod.reset()
    from nc.collectors import local_measure
    local_measure.reset()
