"""Switch-Ports (F6): Fehler-/Drop-Zuwachs je Port; neu in 2.0 für Infrastruktur-Ports
(dort hängt ein Switch/AP oder es ist der Uplink): Link getrennt und Link-Geschwindigkeit
gefallen (z. B. 1000 → 100 Mbit/s, typisch bei defektem Kabel).

Kategorien: ``port_errors`` (detail port_idx, d_err, d_drop), ``port_down``
(detail port_idx, uplink), ``port_speed`` (detail port_idx, from_mbps, to_mbps, uplink)."""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import num
from nc.core.events import emit

_last_port_stats: dict[tuple, dict] = {}
_last_link: dict[tuple, tuple[bool, Optional[float]]] = {}


def reset() -> None:
    _last_port_stats.clear()
    _last_link.clear()


def check_ports(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float,
                infra: Optional[set] = None) -> None:
    infra = infra or set()
    cooldown = s["event_cooldown_seconds"]
    for port in (dev.get("port_table") or []):
        idx = port.get("port_idx")
        key = (mac, idx)
        is_infra = bool(port.get("is_uplink")) or (str(mac).lower(), idx) in infra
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

        if not up:
            continue
        cur = {k: port.get(k, 0) or 0 for k in ("rx_errors", "tx_errors", "rx_dropped", "tx_dropped")}
        prev = _last_port_stats.get(key)
        _last_port_stats[key] = cur
        if prev is None:
            continue
        d_err = (cur["rx_errors"] - prev["rx_errors"]) + (cur["tx_errors"] - prev["tx_errors"])
        d_drop = (cur["rx_dropped"] - prev["rx_dropped"]) + (cur["tx_dropped"] - prev["tx_dropped"])
        limit = s["unifi_port_error_delta_warn"]
        if d_err >= limit or d_drop >= limit:
            emit("unifi", "warning", "port_errors",
                 f"Port {idx} an '{name}': +{d_err} Fehler, +{d_drop} Drops seit letzter Prüfung",
                 device_name=name, floor=floor,
                 detail={"port_idx": idx, "d_err": d_err, "d_drop": d_drop}, ts=now)
