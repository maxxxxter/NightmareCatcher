"""NightmareCatcher-Server im Heimnetz per mDNS finden (Konzept 2.1 Regel 3).

Gemeinsam für den Agenten (Kopplung, P13) und die lokale App (Rollenwechsel, P14/P17).
Der Server kündigt sich als ``_nmcatcher._tcp.local.`` an (server/nc/collectors/mdns.py).
``zeroconf`` ist optional: ohne die Bibliothek liefert ``discover`` eine leere Liste.
"""
from __future__ import annotations

import ipaddress
import threading
import time
from typing import Optional

SERVICE_TYPE = "_nmcatcher._tcp.local."
APP_ID = "NightmareCatcher"


def service_entry(info) -> Optional[dict]:
    props = {}
    for k, v in (info.properties or {}).items():
        try:
            props[k.decode() if isinstance(k, bytes) else str(k)] = v.decode() if isinstance(v, bytes) else (v or "")
        except Exception:  # noqa: BLE001
            continue
    if props.get("app") and props.get("app") != APP_ID:
        return None
    addrs = []
    for raw in info.addresses or []:
        try:
            addrs.append(str(ipaddress.ip_address(raw)))
        except ValueError:
            continue
    v4 = [a for a in addrs if ":" not in a]
    if not v4 or not info.port:
        return None
    name = props.get("name") or info.name.split(".")[0]
    return {"name": name, "url": f"http://{v4[0]}:{info.port}", "addresses": v4,
            "version": props.get("version") or "", "port": info.port}


def discover(timeout: float = 3.0) -> list[dict]:
    """Sucht NightmareCatcher-Server im Heimnetz. Liste von
    {name, url, addresses, version, port}; leer ohne zeroconf oder ohne Fund."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except Exception:  # noqa: BLE001
        return []

    found: dict[str, dict] = {}
    lock = threading.Lock()

    class Listener(ServiceListener):
        def _add(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=1500)
            entry = service_entry(info) if info else None
            if entry:
                with lock:
                    found[name] = entry

        add_service = _add
        update_service = _add

        def remove_service(self, zc, type_, name):
            with lock:
                found.pop(name, None)

    try:
        zc = Zeroconf()
    except Exception:  # noqa: BLE001 - z. B. kein Netz
        return []
    try:
        ServiceBrowser(zc, SERVICE_TYPE, Listener())
        time.sleep(max(0.5, timeout))
    finally:
        zc.close()
    with lock:
        return sorted(found.values(), key=lambda e: e["name"].lower())
