"""Interner Durchsatz für die Tachos (Konzept Abschnitt 10).

Liest die Raten aus dem ohnehin laufenden Geräte-Abruf (kein zusätzlicher Abruf):
- alte API ``stat/device``: je Gerät ``uplink`` und je Switch ``port_table[]`` mit
  ``rx_bytes-r``/``tx_bytes-r`` (Byte/s, vom Controller gemittelt) und ``speed`` (Mbit/s);
- Rückfall Integration API: nur Uplink-Raten je Gerät (``normalize.py`` rechnet sie
  in dasselbe Format um).

Gespeichert wird in **Bit/s** (``repo_lan_throughput``): Uplinks aller Geräte
(``port_idx`` None) und alle Ports mit ``up``. Der Gateway-Uplink und WAN-Ports sind
die Internetleitung und gehören zum Speed-Monitor; sie werden übersprungen.

Ereignis ``lan_saturation``, wenn ein Uplink oder Infrastruktur-Port in zwei
Abfragen nacheinander über ``lan_util_warn_pct`` liegt (Cooldown je Port).
"""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import GATEWAY_TYPES, dev_name, fmt_bps, infra_ports, num
from nc.core.events import emit
from nc.core.grading import grade
from nc.db import repo_lan_throughput

CONSECUTIVE = 2

status: dict = {"source": "none", "ts": None}
# (device_mac, port_idx) -> {"port_name", "is_uplink"}; port_idx None = Geräte-Uplink
port_meta: dict[tuple, dict] = {}
_over: dict[tuple, int] = {}


def reset() -> None:
    status.update({"source": "none", "ts": None})
    port_meta.clear()
    _over.clear()


def _rate(d: dict, key: str) -> Optional[float]:
    v = num(d.get(key))
    return v * 8 if v is not None else None


def _is_wan_port(p: dict) -> bool:
    text = f"{p.get('network_name') or ''} {p.get('name') or ''} {p.get('ifname') or ''}".lower()
    return "wan" in text or bool(p.get("is_uplink"))


def collect(devices: list[dict]) -> list[dict]:
    """Messwerte (Bit/s) aus der Geräteliste; aktualisiert ``port_meta``."""
    samples: list[dict] = []
    for dev in devices:
        mac = str(dev.get("mac") or "").lower()
        if not mac:
            continue
        is_gw = dev.get("type") in GATEWAY_TYPES
        up = dev.get("uplink") if isinstance(dev.get("uplink"), dict) else {}
        rx, tx = _rate(up, "rx_bytes-r"), _rate(up, "tx_bytes-r")
        if not is_gw and (rx is not None or tx is not None):
            link = num(up.get("speed")) or num(up.get("max_speed")) or None
            samples.append({"device_mac": mac, "port_idx": None, "rx_bps": rx, "tx_bps": tx, "link_mbps": link})
            port_meta[(mac, None)] = {"port_name": "Uplink", "is_uplink": True}
        for p in dev.get("port_table") or []:
            idx = p.get("port_idx")
            if idx is None or not p.get("up"):
                continue
            if is_gw and _is_wan_port(p):
                continue
            rx, tx = _rate(p, "rx_bytes-r"), _rate(p, "tx_bytes-r")
            if rx is None and tx is None:
                continue
            link = num(p.get("speed")) or None
            samples.append({"device_mac": mac, "port_idx": int(idx), "rx_bps": rx, "tx_bps": tx, "link_mbps": link})
            port_meta[(mac, int(idx))] = {"port_name": p.get("name") or f"Port {idx}",
                                          "is_uplink": bool(p.get("is_uplink"))}
    return samples


def check_saturation(samples: list[dict], devices: list[dict], s: dict, now: float,
                     floors: Optional[dict] = None) -> None:
    floors = floors or {}
    names = {str(d.get("mac") or "").lower(): dev_name(d) for d in devices}
    infra = infra_ports(devices)
    seen = set()
    for smp in samples:
        mac, idx = smp["device_mac"], smp["port_idx"]
        meta = port_meta.get((mac, idx), {})
        if not (idx is None or meta.get("is_uplink") or (mac, idx) in infra):
            continue
        key = (mac, idx)
        seen.add(key)
        util = repo_lan_throughput.utilization_pct(smp["rx_bps"], smp["tx_bps"], smp["link_mbps"])
        level = grade(util, s["lan_util_warn_pct"], s["lan_util_crit_pct"])
        if level not in ("warning", "critical"):
            _over.pop(key, None)
            continue
        _over[key] = _over.get(key, 0) + 1
        if _over[key] < CONSECUTIVE:
            continue
        name = names.get(mac, mac)
        what = f"Uplink von '{name}'" if idx is None else f"{meta.get('port_name') or f'Port {idx}'} an '{name}'"
        emit("unifi", level, "lan_saturation",
             f"{what} zu {util:.0f} % ausgelastet (↓ {fmt_bps(smp['rx_bps'])}, ↑ {fmt_bps(smp['tx_bps'])} "
             f"bei {smp['link_mbps']:.0f} Mbit/s) - kann Ruckler bei Geräten dahinter erklären",
             device_name=name, floor=floors.get(mac),
             detail={"device_mac": mac, "port_idx": idx, "utilization_pct": util, "rx_bps": smp["rx_bps"],
                     "tx_bps": smp["tx_bps"], "link_mbps": smp["link_mbps"]},
             ts=now, cooldown_key=(mac, idx), cooldown=s["event_cooldown_seconds"])
    for key in list(_over):
        if key not in seen:
            _over.pop(key, None)


def process(devices: list[dict], s: dict, now: float, source: str, floors: Optional[dict] = None) -> int:
    """Durchsatz speichern und Auslastung prüfen. Gibt die Anzahl gespeicherter Werte zurück."""
    if not s.get("monitor_lan_throughput", True):
        return 0
    samples = collect(devices)
    if samples:
        repo_lan_throughput.insert(samples, now)
        status.update({"source": source, "ts": now})
        check_saturation(samples, devices, s, now, floors)
    return len(samples)
