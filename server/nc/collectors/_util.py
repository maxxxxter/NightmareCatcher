"""Kleine Helfer für die UniFi-Collectors."""
from __future__ import annotations

from typing import Optional

GATEWAY_TYPES = ("ugw", "udm", "uxg")


def num(v) -> Optional[float]:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def dev_name(dev: dict) -> str:
    return dev.get("name") or dev.get("model") or dev.get("mac") or "unbekannt"


def fmt_bps(bps: Optional[float]) -> str:
    """Bit/s lesbar: kbit/s, Mbit/s, Gbit/s."""
    if bps is None:
        return "–"
    for unit, div in (("Gbit/s", 1e9), ("Mbit/s", 1e6), ("kbit/s", 1e3)):
        if bps >= div:
            value = bps / div
            return f"{value:.1f} {unit}".replace(".", ",") if value < 100 else f"{value:.0f} {unit}"
    return f"{bps:.0f} bit/s"


def uplink_of(dev: dict) -> tuple[Optional[str], Optional[int]]:
    """(MAC des übergeordneten Geräts, Port dort) aus uplink/last_uplink der alten API."""
    for key in ("uplink", "last_uplink"):
        up = dev.get(key)
        if isinstance(up, dict) and up.get("uplink_mac"):
            port = up.get("uplink_remote_port")
            try:
                port = int(port) if port is not None else None
            except (TypeError, ValueError):
                port = None
            return str(up["uplink_mac"]).lower(), port
    return None, None


def infra_ports(devices: list[dict]) -> set[tuple[str, int]]:
    """(Switch-MAC, Port), an denen ein anderes UniFi-Gerät hängt (Infrastruktur-Ports)."""
    out = set()
    for d in devices:
        parent, port = uplink_of(d)
        if parent and port is not None:
            out.add((parent, port))
    return out
