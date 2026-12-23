"""Clients aus UniFi (F5): welcher Client an welchem AP/Switch-Port, WLAN-Werte je Client,
Netzplan-Verbindungen (Gateway → Switch → AP → Client), neue Geräte erkennen.

- Schreibt ``clients`` (Name nur, wenn noch keiner gesetzt ist: Agent-Namen bleiben),
  ``client_samples`` (Quelle ``unifi``, höchstens alle ``SAMPLE_EVERY`` s je Client)
  und ``topology_links`` (bei Änderung oder spätestens alle ``TOPO_REFRESH`` s).
- Neue Geräte: beim allerersten Abgleich werden alle vorhandenen Clients still
  übernommen; danach erzeugt jeder unbekannte Client ein Ereignis ``new_device``.
"""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import GATEWAY_TYPES, num, uplink_of
from nc.core.events import emit
from nc.db import repo_clients, repo_settings, repo_topology

SAMPLE_EVERY = 60
TOPO_REFRESH = 600
SEEDED_KEY = "_p2_clients_seeded"

_last_sample: dict[str, float] = {}
_topo_cache: dict[str, tuple] = {}


def reset() -> None:
    _last_sample.clear()
    _topo_cache.clear()


RADIO_BANDS = {"ng": "2.4", "na": "5", "6e": "6", "be": "6"}


def band_of(c: dict) -> Optional[str]:
    radio = str(c.get("radio") or "").lower()
    if radio in RADIO_BANDS:
        return RADIO_BANDS[radio]
    ch = c.get("channel")
    if isinstance(ch, (int, float)) and ch > 0:
        return "2.4" if ch <= 14 else "5"
    return None


def rssi_dbm(c: dict) -> Optional[int]:
    """Signal in dBm. Die alte API liefert ``signal`` (dBm, negativ) und ``rssi`` (relativ, positiv)."""
    sig = num(c.get("signal"))
    if sig is not None and sig < 0:
        return int(sig)
    rssi = num(c.get("rssi"))
    if rssi is not None:
        return int(rssi) if rssi < 0 else int(rssi - 95)
    return None


def client_fields(c: dict) -> dict:
    is_wired = c.get("is_wired")
    fields: dict = {"ip": c.get("ip") or c.get("last_ip")}
    if is_wired is not None:
        fields["is_wired"] = bool(is_wired)
    if not is_wired and c.get("ap_mac"):
        fields["ap_mac"] = str(c["ap_mac"]).lower()
        fields["switch_mac"] = None
        fields["switch_port"] = None
    elif c.get("sw_mac"):
        fields["switch_mac"] = str(c["sw_mac"]).lower()
        port = c.get("sw_port")
        fields["switch_port"] = int(port) if isinstance(port, (int, float)) else None
        fields["ap_mac"] = None
    return {k: v for k, v in fields.items() if v is not None or k in ("ap_mac", "switch_mac", "switch_port")}


def _link(child: str, parent: Optional[str], port: Optional[int], now: float) -> None:
    cached = _topo_cache.get(child)
    if cached and cached[0] == parent and cached[1] == port and now - cached[2] < TOPO_REFRESH:
        return
    repo_topology.upsert(child, parent, port, ts=now)
    _topo_cache[child] = (parent, port, now)


def update_topology(devices: list[dict], clients: Optional[list[dict]], now: float) -> None:
    for d in devices:
        mac = d.get("mac")
        if not mac:
            continue
        parent, port = uplink_of(d)
        if d.get("type") in GATEWAY_TYPES and not parent:
            _link(mac, None, None, now)
        elif parent:
            _link(mac, parent, port, now)
    for c in clients or []:
        mac = c.get("mac")
        if not mac:
            continue
        mac = str(mac).lower()
        if not c.get("is_wired") and c.get("ap_mac"):
            _link(mac, str(c["ap_mac"]).lower(), None, now)
        elif c.get("sw_mac"):
            port = c.get("sw_port")
            _link(mac, str(c["sw_mac"]).lower(), int(port) if isinstance(port, (int, float)) else None, now)


def process_clients(clients: list[dict], device_names: dict[str, str], s: dict, now: float) -> list[str]:
    """Clients abgleichen. Gibt die MACs neu erkannter Geräte zurück."""
    known = {c["mac"]: c for c in repo_clients.list_all()}
    seeded = bool(repo_settings.get(SEEDED_KEY))
    new_macs: list[str] = []
    for c in clients:
        mac = c.get("mac")
        if not mac:
            continue
        mac = str(mac).lower()
        fields = client_fields(c)
        name = c.get("name") or c.get("hostname")
        existing = known.get(mac)
        if name and not (existing and existing.get("name")):
            fields["name"] = name
        if repo_clients.upsert(mac, now, **fields):
            new_macs.append(mac)
            if seeded and s.get("monitor_new_devices", True):
                where = ""
                parent = fields.get("ap_mac") or fields.get("switch_mac")
                if parent:
                    where = f" an '{device_names.get(parent, parent)}'"
                    if fields.get("switch_port") is not None:
                        where += f" Port {fields['switch_port']}"
                label = name or mac
                emit("unifi", "warning", "new_device",
                     f"Neues Gerät im Netz: '{label}' ({mac}{', ' + fields['ip'] if fields.get('ip') else ''}){where}",
                     device_name=label, detail={"mac": mac, "ip": fields.get("ip"), "parent_mac": parent,
                                                "is_wired": fields.get("is_wired")}, ts=now)

        if not c.get("is_wired") and now - _last_sample.get(mac, 0) >= SAMPLE_EVERY:
            rssi = rssi_dbm(c)
            if rssi is not None or c.get("bssid"):
                tx = num(c.get("tx_rate"))
                repo_clients.insert_sample(mac, "unifi", ts=now, rssi=rssi,
                                           channel=c.get("channel") if isinstance(c.get("channel"), int) else None,
                                           band=band_of(c), bssid=c.get("bssid"),
                                           tx_rate_mbps=round(tx / 1000, 1) if tx is not None else None)
                _last_sample[mac] = now
    if not seeded:
        repo_settings.set(SEEDED_KEY, now)
    return new_macs
