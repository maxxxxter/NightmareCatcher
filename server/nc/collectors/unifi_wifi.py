"""WLAN: Funk-Zufriedenheit, Kanalauslastung je AP-Funk, Roaming der Clients (F6)."""
from __future__ import annotations

from collections import deque
from typing import Optional

from nc.collectors import ap_names
from nc.core.events import emit
from nc.core.grading import grade

#: Funk-Code der alten API -> Band (GHz) wie in den Diagnose-Regeln ("2.4", "5", "6").
RADIO_BAND = {"ng": "2.4", "na": "5", "6e": "6"}

ROAM_PINGPONG_COUNT = 4          # ab so vielen AP-Wechseln ...
ROAM_PINGPONG_WINDOW = 600       # ... innerhalb dieses Fensters (s) wird gewarnt

_client_ap: dict[str, str] = {}             # Client-MAC -> AP-MAC (ersatzweise BSSID)
_client_bssid: dict[str, Optional[str]] = {}
_client_roams: dict[str, deque] = {}


def reset() -> None:
    _client_ap.clear()
    _client_bssid.clear()
    _client_roams.clear()


def check_radios(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float) -> None:
    cooldown = s["event_cooldown_seconds"]
    for radio in (dev.get("radio_table_stats") or []):
        # Alte API: name = Schnittstelle ("wifi0"), radio = Funk-Code ("ng"/"na"/"6e").
        radio_code = str(radio.get("radio") or radio.get("name") or "?")
        band = RADIO_BAND.get(radio_code.lower())
        radio_name = f"{band.replace('.', ',')} GHz" if band else radio_code
        base = {"radio": radio_code, "radio_name": radio.get("name") or radio_code, "band": band}
        satisfaction = radio.get("satisfaction")
        cu_total = radio.get("cu_total")
        # -1 bedeutet bei UniFi "keine Daten/keine Clients", nicht "schlecht"
        if satisfaction is not None and satisfaction >= 0:
            level = grade(satisfaction, s["wifi_satisfaction_warn"], s["wifi_satisfaction_crit"], higher_is_bad=False)
            if level in ("warning", "critical"):
                text = "Zufriedenheit nur" if level == "critical" else "Zufriedenheit"
                emit("unifi", level, "wifi_quality", f"WLAN-Funk {radio_name} an '{name}': {text} {satisfaction}%",
                     device_name=name, floor=floor, detail={**base, "satisfaction": satisfaction},
                     ts=now, cooldown_key=(mac, base["radio_name"], "wifi_quality"), cooldown=cooldown)
        if cu_total is not None:
            level = grade(cu_total, s["wifi_cu_warn"], s["wifi_cu_crit"])
            if level in ("warning", "critical"):
                emit("unifi", level, "wifi_congestion", f"WLAN-Funk {radio_name} an '{name}': Kanalauslastung {cu_total}%",
                     device_name=name, floor=floor, detail={**base, "cu_total": cu_total},
                     ts=now, cooldown_key=(mac, base["radio_name"], "wifi_congestion"), cooldown=cooldown)


def _ap_label(ap_key: str, bssid: Optional[str], names: dict[str, str], ap_macs: Optional[set]) -> str:
    """AP-Name über Geräte-MAC oder BSSID; Rückfall BSSID, zuletzt die AP-MAC."""
    return (ap_names.resolve(ap_key, names, ap_macs) or ap_names.resolve(bssid, names, ap_macs)
            or bssid or ap_key)


def check_roaming(clients: list[dict], device_names: dict[str, str], s: dict, now: float,
                  ap_macs: Optional[set] = None) -> None:
    """AP-Wechsel der WLAN-Clients; häufige Wechsel (Ping-Pong) erzeugen eine Warnung.

    Erkannt wird über ``ap_mac`` (Geräte-MAC des AP), ersatzweise über die BSSID.
    Im Text steht der AP-Name (:mod:`nc.collectors.ap_names`), Rückfall MAC/BSSID;
    MACs und BSSIDs bleiben im ``detail``.
    """
    for c in clients:
        if c.get("is_wired"):
            continue
        mac = c.get("mac")
        bssid = (c.get("bssid") or "").lower() or None
        ap_key = (c.get("ap_mac") or "").lower() or bssid
        if not mac or not ap_key:
            continue
        prev_ap = _client_ap.get(mac)
        prev_bssid = _client_bssid.get(mac)
        _client_ap[mac] = ap_key
        _client_bssid[mac] = bssid
        if prev_ap is None or prev_ap == ap_key:
            continue
        client_name = c.get("name") or c.get("hostname") or mac
        old_ap = _ap_label(prev_ap, prev_bssid, device_names, ap_macs)
        new_ap = _ap_label(ap_key, bssid, device_names, ap_macs)
        roams = _client_roams.setdefault(mac, deque(maxlen=20))
        roams.append(now)
        recent = [t for t in roams if now - t <= ROAM_PINGPONG_WINDOW]
        detail = {"mac": mac, "from_ap": prev_ap, "to_ap": ap_key, "from_ap_name": old_ap, "to_ap_name": new_ap,
                  "from_bssid": prev_bssid, "to_bssid": bssid}
        if len(recent) >= ROAM_PINGPONG_COUNT:
            emit("unifi", "warning", "wifi_roaming",
                 f"Ping-Pong-Roaming: '{client_name}' wechselte {len(recent)}x in "
                 f"{ROAM_PINGPONG_WINDOW // 60} min den Access Point (zuletzt '{old_ap}' → '{new_ap}') - "
                 f"typische Ursache für Verbindungsabbrüche",
                 device_name=client_name, detail={**detail, "roams": len(recent)}, ts=now,
                 cooldown_key=(mac, "roam_pingpong"), cooldown=s["event_cooldown_seconds"])
        else:
            emit("unifi", "info", "wifi_roaming",
                 f"'{client_name}' wechselte den Access Point: '{old_ap}' → '{new_ap}'",
                 device_name=client_name, detail=detail, ts=now)
