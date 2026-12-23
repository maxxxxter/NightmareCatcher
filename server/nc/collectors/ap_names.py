"""Access-Point-Namen zu MAC-Adresse oder BSSID (für Roaming-Texte).

Ein WLAN-Client sieht die **BSSID** seines Funknetzes, nicht die Geräte-MAC des
Access Points. UniFi leitet die BSSIDs aus der Geräte-MAC ab (anderes erstes
Oktett mit gesetztem „lokal verwaltet“-Bit und/oder letztes Oktett hochgezählt),
je Funk und SSID eine eigene. Auflösung in dieser Reihenfolge:

1. Geräte-MAC eines bekannten UniFi-Geräts (z. B. ``ap_mac`` aus ``stat/sta``),
2. BSSID aus der ``vap_table`` der APs (alte API; wird bei jedem Abruf gelernt),
3. MAC-Nähe: Oktette 2–5 gleich, erstes Oktett bis auf die unteren Bits gleich,
   letztes Oktett höchstens ``NEAR_MAX`` entfernt; nur wenn genau ein AP am
   nächsten liegt,
4. sonst ``None`` – Aufrufer zeigen dann die BSSID/MAC selbst an (Rückfall).
"""
from __future__ import annotations

from typing import Iterable, Optional

#: Höchster Abstand im letzten Oktett für die MAC-Nähe.
NEAR_MAX = 15
#: Bits im ersten Oktett, die UniFi für abgeleitete BSSIDs setzt (lokal verwaltet + Index).
_FIRST_OCTET_MASK = 0x0E

_bssid_to_ap: dict[str, str] = {}      # BSSID -> Geräte-MAC des AP


def reset() -> None:
    _bssid_to_ap.clear()


def _norm(mac: Optional[str]) -> Optional[str]:
    if not mac:
        return None
    m = str(mac).strip().lower().replace("-", ":")
    return m or None


def _octets(mac: str) -> Optional[list[int]]:
    parts = mac.split(":")
    if len(parts) != 6:
        return None
    try:
        return [int(p, 16) for p in parts]
    except ValueError:
        return None


def learn(devices: list[dict]) -> None:
    """BSSIDs aus der ``vap_table`` der Access Points merken (alte API)."""
    for dev in devices or []:
        ap_mac = _norm(dev.get("mac"))
        if not ap_mac:
            continue
        for vap in dev.get("vap_table") or []:
            bssid = _norm(vap.get("bssid")) if isinstance(vap, dict) else None
            if bssid:
                _bssid_to_ap[bssid] = ap_mac


def bssid_map() -> dict[str, str]:
    return dict(_bssid_to_ap)


def _nearest(value: str, candidates: Iterable[str]) -> Optional[str]:
    target = _octets(value)
    if target is None:
        return None
    best: list[tuple[tuple[int, int], str]] = []
    for mac in candidates:
        o = _octets(mac)
        if o is None or o[1:5] != target[1:5]:
            continue
        if (o[0] | _FIRST_OCTET_MASK) != (target[0] | _FIRST_OCTET_MASK):
            continue
        dist = abs(o[5] - target[5])
        if dist > NEAR_MAX:
            continue
        best.append(((0 if o[0] == target[0] else 1, dist), mac))
    if not best:
        return None
    best.sort()
    if len(best) > 1 and best[0][0] == best[1][0]:
        return None                         # zwei APs gleich nah: lieber nicht raten
    return best[0][1]


def resolve(value: Optional[str], names: dict[str, str],
            ap_macs: Optional[Iterable[str]] = None) -> Optional[str]:
    """Name des Access Points zu einer Geräte-MAC oder BSSID, sonst ``None``.

    ``names``: Geräte-MAC -> Name (z. B. ``unifi_devices.device_names()`` oder
    ``repo_unifi.latest_names()``). ``ap_macs``: nur diese Geräte für die MAC-Nähe
    zulassen (z. B. alle mit Typ ``uap``); ohne Angabe alle aus ``names``.
    """
    v = _norm(value)
    if not v:
        return None
    lower = {_norm(k): n for k, n in names.items() if k and n}
    if v in lower:
        return lower[v]
    ap = _bssid_to_ap.get(v)
    if ap and ap in lower:
        return lower[ap]
    candidates = [m for m in (_norm(x) for x in (ap_macs if ap_macs is not None else lower)) if m in lower]
    near = _nearest(v, candidates)
    return lower.get(near) if near else None


def label(value: Optional[str], names: dict[str, str], ap_macs: Optional[Iterable[str]] = None) -> Optional[str]:
    """Wie :func:`resolve`, aber mit Rückfall auf den Wert selbst (BSSID/MAC)."""
    return resolve(value, names, ap_macs) or value
