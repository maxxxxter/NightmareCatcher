"""Switch-Ports (F6): Fehler-/Drop-Zuwachs je Port; neu in 2.0 für Infrastruktur-Ports
(dort hängt ein Switch/AP oder es ist der Uplink): Link getrennt und Link-Geschwindigkeit
gefallen (z. B. 1000 → 100 Mbit/s, typisch bei defektem Kabel).

Kategorien: ``port_errors`` (detail port_idx, d_err, d_drop), ``port_down``
(detail port_idx, uplink), ``port_speed`` (detail port_idx, from_mbps, to_mbps, uplink).

Fehler-/Drop-Zähler liefert nur die alte API (``legacy``). Nur daraus werden
Zuwächse berechnet; wechselt die Quelle (alte API ↔ Integration API), werden
die Vorwerte verworfen, damit kein Scheinzuwachs („+5000 Fehler“) entsteht.
Fehlende Zähler gelten als unbekannt (None), nicht als 0. Ein Port ohne
Zustand (``up`` None, Integration API ohne ``state``) löst kein ``port_down`` aus."""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import num
from nc.core.events import emit

_COUNTERS = ("rx_errors", "tx_errors", "rx_dropped", "tx_dropped")
_last_port_stats: dict[tuple, dict] = {}   # (mac, port) -> Zähler (nur Quelle legacy)
_last_source: dict[str, str] = {}          # mac -> Quelle der letzten Prüfung
_last_link: dict[tuple, tuple[bool, Optional[float]]] = {}


def reset() -> None:
    _last_port_stats.clear()
    _last_link.clear()
    _last_source.clear()


def _delta(cur: dict, prev: dict, a: str, b: str) -> Optional[int]:
    """Zuwachs zweier Zähler; None, wenn ein Wert fehlt."""
    parts = []
    for k in (a, b):
        if cur.get(k) is None or prev.get(k) is None:
            continue
        parts.append(cur[k] - prev[k])
    return sum(parts) if parts else None


def check_ports(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float,
                infra: Optional[set] = None) -> None:
    infra = infra or set()
    cooldown = s["event_cooldown_seconds"]
    source = "integration" if dev.get("_source") == "integration" else "legacy"
    if _last_source.get(mac) != source:
        # Quellwechsel: Zählerstände der anderen Quelle sind nicht vergleichbar
        for k in [k for k in _last_port_stats if k[0] == mac]:
            del _last_port_stats[k]
        _last_source[mac] = source
    for port in (dev.get("port_table") or []):
        idx = port.get("port_idx")
        key = (mac, idx)
        is_infra = bool(port.get("is_uplink")) or (str(mac).lower(), idx) in infra
        if port.get("up") is None and source == "integration":
            continue  # Zustand unbekannt: weder port_down noch Zähler
        up = bool(port.get("up"))
        speed = num(port.get("speed")) or None

        prev_link = _last_link.get(key)
        _last_link[key] = (up, speed if up else (prev_link[1] if prev_link else None))
        if is_infra and prev_link is not None:
            was_up, prev_speed = prev_link
            label = "Uplink-Port" if port.get("is_uplink") else "Port"
            if was_up and not up:
                emit("unifi", "warning", "port_down",
                     f"{label} {idx} an '{name}' getrennt - dahinter hängendes Netzgerät nicht erreichbar",
                     device_name=name, floor=floor, detail={"port_idx": idx, "uplink": bool(port.get("is_uplink"))},
                     ts=now, cooldown_key=(mac, idx, "down"), cooldown=cooldown)
            elif was_up and up and prev_speed and speed and speed < prev_speed:
                emit("unifi", "warning", "port_speed",
                     f"{label} {idx} an '{name}': Link-Geschwindigkeit gefallen von {prev_speed:.0f} auf "
                     f"{speed:.0f} Mbit/s - häufig Kabel oder Stecker defekt",
                     device_name=name, floor=floor,
                     detail={"port_idx": idx, "from_mbps": prev_speed, "to_mbps": speed,
                             "uplink": bool(port.get("is_uplink"))},
                     ts=now, cooldown_key=(mac, idx, "speed"), cooldown=cooldown)

        if not up or source != "legacy":
            continue
        cur = {k: num(port.get(k)) for k in _COUNTERS}
        prev = _last_port_stats.get(key)
        _last_port_stats[key] = cur
        if prev is None:
            continue
        d_err = _delta(cur, prev, "rx_errors", "tx_errors")
        d_drop = _delta(cur, prev, "rx_dropped", "tx_dropped")
        limit = s["unifi_port_error_delta_warn"]
        if (d_err is not None and d_err >= limit) or (d_drop is not None and d_drop >= limit):
            d_err, d_drop = int(d_err or 0), int(d_drop or 0)
            emit("unifi", "warning", "port_errors",
                 f"Port {idx} an '{name}': +{d_err} Fehler, +{d_drop} Drops seit letzter Prüfung",
                 device_name=name, floor=floor,
                 detail={"port_idx": idx, "d_err": d_err, "d_drop": d_drop}, ts=now)
