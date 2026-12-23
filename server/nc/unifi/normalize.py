"""Übersetzt Antworten der Integration API in das Format der alten API (``stat/device``,
``stat/sta``), damit alle Collectors nur ein Format kennen.

Ergebnis-Geräte tragen ``"_source": "integration"``. Was die Integration API nicht
liefert (Fehlerzähler je Port, Funk-Zufriedenheit, Kanalauslastung, Raten je Port),
fehlt einfach; die Collectors behandeln fehlende Felder als „keine Daten“.

**[ANNAHME, am echten Controller prüfen]** Feldnamen der Integration API.
"""
from __future__ import annotations

from typing import Any, Optional

GATEWAY_TYPES = ("ugw", "udm", "uxg")


def _num(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _first(d: dict, *keys: str) -> Any:
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None


def norm_mac(mac: Any) -> Optional[str]:
    if not mac or not isinstance(mac, str):
        return None
    m = mac.strip().lower().replace("-", ":")
    if ":" not in m and len(m) == 12:
        m = ":".join(m[i:i + 2] for i in range(0, 12, 2))
    return m


def guess_type(dev: dict) -> Optional[str]:
    """Gerätetyp im Stil der alten API (``usw``, ``uap``, ``udm``/``ugw``)."""
    features = dev.get("features")
    names: set[str] = set()
    if isinstance(features, dict):
        names = {k.lower() for k, v in features.items() if v not in (None, False)}
    elif isinstance(features, list):
        names = {str(f).lower() for f in features}
    model = str(dev.get("model") or "").upper()
    if "gateway" in names or "routing" in names or model.startswith(("UDM", "UDR", "UXG", "UCG", "USG", "UDW", "UX")):
        return "udm"
    if "accesspoint" in names or model.startswith(("U6", "U7", "UAP", "UAL", "UAC", "E7", "UWB")):
        return "uap"
    if "switching" in names or model.startswith(("USW", "US-", "US8", "US16", "US24", "US48", "USL", "USM", "USP")):
        return "usw"
    return None


def _state(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return 1 if str(value).upper() in ("ONLINE", "CONNECTED", "UP") else 0


def device_from_integration(dev: dict, detail: Optional[dict] = None, stats: Optional[dict] = None,
                            id_to_mac: Optional[dict[str, str]] = None) -> dict:
    """Ein Gerät der Integration API (Liste + optional Detail + Statistik) im alten Format."""
    d = {**dev, **(detail or {})}
    stats = stats or {}
    mac = norm_mac(_first(d, "macAddress", "mac")) or str(d.get("id") or "unknown")
    out: dict = {
        "_source": "integration",
        "_id": d.get("id"),
        "mac": mac,
        "name": d.get("name"),
        "model": d.get("model"),
        "type": guess_type(d),
        "state": _state(d.get("state")),
        "ip": _first(d, "ipAddress", "ip"),
        "version": _first(d, "firmwareVersion", "version"),
    }
    uptime = _first(stats, "uptimeSec", "uptime")
    if uptime is not None:
        out["uptime"] = int(_num(uptime) or 0)
    cpu, mem = _num(_first(stats, "cpuUtilizationPct", "cpuUtilization")), \
        _num(_first(stats, "memoryUtilizationPct", "memoryUtilization"))
    if cpu is not None or mem is not None:
        out["system-stats"] = {"cpu": cpu, "mem": mem}

    # Uplink: Ziel-Gerät aus dem Detail, Raten (Bit/s) aus der Statistik
    uplink: dict = {}
    up_detail = d.get("uplink") if isinstance(d.get("uplink"), dict) else {}
    parent_id = _first(up_detail, "deviceId", "uplinkDeviceId")
    if parent_id and id_to_mac:
        uplink["uplink_mac"] = id_to_mac.get(str(parent_id))
    port = _first(up_detail, "portIdx", "port")
    if port is not None:
        uplink["uplink_remote_port"] = port
    up_stats = stats.get("uplink") if isinstance(stats.get("uplink"), dict) else {}
    tx_bps, rx_bps = _num(_first(up_stats, "txRateBps", "txRate")), _num(_first(up_stats, "rxRateBps", "rxRate"))
    if tx_bps is not None:
        uplink["tx_bytes-r"] = tx_bps / 8
    if rx_bps is not None:
        uplink["rx_bytes-r"] = rx_bps / 8
    speed = _num(_first(up_detail, "speedMbps", "linkSpeedMbps")) or _num(_first(up_stats, "speedMbps"))
    if speed:
        uplink["speed"] = speed
    if uplink:
        out["uplink"] = uplink

    # Ports (nur Zustand und Link-Geschwindigkeit, keine Raten)
    interfaces = d.get("interfaces") if isinstance(d.get("interfaces"), dict) else {}
    ports = interfaces.get("ports") if isinstance(interfaces.get("ports"), list) else []
    if ports:
        out["port_table"] = [{
            "port_idx": _first(p, "idx", "portIdx", "index"),
            "name": p.get("name"),
            # fehlt state, ist der Zustand unbekannt (None) - nicht "getrennt"
            "up": (str(p["state"]).upper() == "UP") if p.get("state") not in (None, "") else None,
            "speed": _num(_first(p, "speedMbps", "speed")) or 0,
        } for p in ports if isinstance(p, dict)]
    return out


def client_from_integration(c: dict, id_to_device: Optional[dict[str, dict]] = None) -> dict:
    """Ein Client der Integration API im Format von ``stat/sta``."""
    id_to_device = id_to_device or {}
    ctype = str(c.get("type") or "").upper()
    is_wired = ctype == "WIRED" if ctype else None
    parent = id_to_device.get(str(c.get("uplinkDeviceId"))) if c.get("uplinkDeviceId") else None
    out: dict = {
        "_source": "integration",
        "mac": norm_mac(_first(c, "macAddress", "mac")),
        "name": c.get("name"),
        "ip": _first(c, "ipAddress", "ip"),
        "is_wired": is_wired,
    }
    if parent:
        parent_mac = parent.get("mac")
        if is_wired is False or parent.get("type") == "uap":
            out["ap_mac"] = parent_mac
        else:
            out["sw_mac"] = parent_mac
    return out
