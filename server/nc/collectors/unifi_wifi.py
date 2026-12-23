"""WLAN: Funk-Zufriedenheit, Kanalauslastung je AP-Funk, Roaming der Clients (F6)."""
from __future__ import annotations

from collections import deque
from typing import Optional

from nc.core.events import emit
from nc.core.grading import grade

ROAM_PINGPONG_COUNT = 4          # ab so vielen AP-Wechseln ...
ROAM_PINGPONG_WINDOW = 600       # ... innerhalb dieses Fensters (s) wird gewarnt

_client_ap: dict[str, str] = {}
_client_roams: dict[str, deque] = {}


def reset() -> None:
    _client_ap.clear()
    _client_roams.clear()


def check_radios(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float) -> None:
    cooldown = s["event_cooldown_seconds"]
    for radio in (dev.get("radio_table_stats") or []):
        radio_name = radio.get("name") or radio.get("radio") or "?"
        satisfaction = radio.get("satisfaction")
        cu_total = radio.get("cu_total")
        # -1 bedeutet bei UniFi "keine Daten/keine Clients", nicht "schlecht"
        if satisfaction is not None and satisfaction >= 0:
            level = grade(satisfaction, s["wifi_satisfaction_warn"], s["wifi_satisfaction_crit"], higher_is_bad=False)
            if level in ("warning", "critical"):
                text = "Zufriedenheit nur" if level == "critical" else "Zufriedenheit"
                emit("unifi", level, "wifi_quality", f"WLAN-Funk {radio_name} an '{name}': {text} {satisfaction}%",
                     device_name=name, floor=floor, detail={"radio": radio_name, "satisfaction": satisfaction},
                     ts=now, cooldown_key=(mac, radio_name, "wifi_quality"), cooldown=cooldown)
        if cu_total is not None:
            level = grade(cu_total, s["wifi_cu_warn"], s["wifi_cu_crit"])
            if level in ("warning", "critical"):
                emit("unifi", level, "wifi_congestion", f"WLAN-Funk {radio_name} an '{name}': Kanalauslastung {cu_total}%",
                     device_name=name, floor=floor, detail={"radio": radio_name, "cu_total": cu_total},
                     ts=now, cooldown_key=(mac, radio_name, "wifi_congestion"), cooldown=cooldown)


def check_roaming(clients: list[dict], device_names: dict[str, str], s: dict, now: float) -> None:
    """AP-Wechsel der WLAN-Clients; häufige Wechsel (Ping-Pong) erzeugen eine Warnung."""
    for c in clients:
        if c.get("is_wired"):
            continue
        mac, ap_mac = c.get("mac"), c.get("ap_mac")
        if not mac or not ap_mac:
            continue
        prev_ap = _client_ap.get(mac)
        _client_ap[mac] = ap_mac
        if prev_ap is None or prev_ap == ap_mac:
            continue
        client_name = c.get("name") or c.get("hostname") or mac
        old_ap = device_names.get(prev_ap, prev_ap)
        new_ap = device_names.get(ap_mac, ap_mac)
        roams = _client_roams.setdefault(mac, deque(maxlen=20))
        roams.append(now)
        recent = [t for t in roams if now - t <= ROAM_PINGPONG_WINDOW]
        if len(recent) >= ROAM_PINGPONG_COUNT:
            emit("unifi", "warning", "wifi_roaming",
                 f"Ping-Pong-Roaming: '{client_name}' wechselte {len(recent)}x in "
                 f"{ROAM_PINGPONG_WINDOW // 60} min den Access Point (zuletzt '{old_ap}' → '{new_ap}') - "
                 f"typische Ursache für Verbindungsabbrüche",
                 device_name=client_name, detail={"mac": mac, "roams": len(recent)}, ts=now,
                 cooldown_key=(mac, "roam_pingpong"), cooldown=s["event_cooldown_seconds"])
        else:
            emit("unifi", "info", "wifi_roaming",
                 f"'{client_name}' wechselte den Access Point: '{old_ap}' → '{new_ap}'",
                 device_name=client_name, detail={"mac": mac, "from_ap": prev_ap, "to_ap": ap_mac}, ts=now)
