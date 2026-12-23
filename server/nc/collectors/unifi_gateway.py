"""Gateway: CPU, Speicher, Temperatur, Neustart; WAN-Grundabfrage aus ``stat/health`` (F6)."""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import num
from nc.core import state
from nc.core.events import emit
from nc.core.grading import grade
from nc.db import repo_unifi, repo_wan_context

# Neustart-Erkennung: letzte bekannte Uptime je Gateway (mac -> Sekunden). Die
# UDM liefert erst 2-5 min nach dem Boot wieder Daten, eine feste Schwelle
# (Uptime < 3 x Abfrageintervall) verpasst den Neustart daher oft. Erkannt wird
# er jetzt daran, dass die Uptime kleiner ist als beim letzten Mal - auch über
# einen Server-Neustart hinweg (letzter Wert aus der Tabelle unifi_devices).
FRESH_BOOT_S = 600
_last_uptime: dict[str, float] = {}
_loaded = False


def reset() -> None:
    global _loaded
    _last_uptime.clear()
    _loaded = False


def prime_from_db(gateway_types) -> None:
    """Letzte gespeicherte Uptime der Gateways laden (einmal, vor dem ersten
    Überschreiben der Tabelle durch den aktuellen Abruf)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        for d in repo_unifi.latest_devices():
            if d.get("device_type") in gateway_types and d.get("uptime") is not None:
                _last_uptime.setdefault(d["device_mac"], float(d["uptime"]))
    except Exception:  # noqa: BLE001 - ohne DB-Stand: wie ein erster Wert
        pass


def _check_reboot(name: str, mac: str, uptime, s: dict, now: float, floor: Optional[str]) -> None:
    up = num(uptime)
    if up is None:
        return
    prev = _last_uptime.get(mac)
    _last_uptime[mac] = up
    cooldown = s["event_cooldown_seconds"]
    if prev is not None:
        if up < prev:
            emit("unifi", "critical", "gateway_reboot",
                 f"Router '{name}' wurde neu gestartet (Uptime {int(up)} s, zuvor {int(prev)} s) - "
                 f"erklärt Verbindungsabbrüche zu diesem Zeitpunkt",
                 device_name=name, floor=floor, detail={"uptime": uptime, "previous_uptime": prev},
                 ts=now, cooldown_key=(mac, "gw_reboot"), cooldown=cooldown)
        return
    if up < FRESH_BOOT_S:
        # Erster Wert ohne Vergleich: kein gesicherter Neustart, nur Hinweis
        emit("unifi", "info", "gateway_reboot",
             f"Router '{name}' läuft erst seit {int(up)} s - möglicherweise kurz zuvor neu gestartet",
             device_name=name, floor=floor, detail={"uptime": uptime, "first_value": True},
             ts=now, cooldown_key=(mac, "gw_reboot"), cooldown=cooldown)


def check_gateway(dev: dict, s: dict, now: float, floor: Optional[str], alerts: bool = True) -> None:
    """CPU, Speicher, Temperatur und Neustart des Gateways."""
    name = dev.get("name") or dev.get("model") or dev.get("mac", "Gateway")
    mac = dev.get("mac", "gateway")
    stats = dev.get("system-stats") or {}
    cpu, mem = num(stats.get("cpu")), num(stats.get("mem"))
    temp = dev.get("general_temperature")
    if temp is None:
        temps = [t.get("value") for t in (dev.get("temperatures") or []) if isinstance(t.get("value"), (int, float))]
        temp = round(max(temps), 1) if temps else None
    uptime = dev.get("uptime")

    levels = {}
    for key, value, warn, crit, label, unit in (
        ("cpu", cpu, s["gw_cpu_warn"], s["gw_cpu_crit"], "CPU-Auslastung", "%"),
        ("mem", mem, s["gw_mem_warn"], s["gw_mem_crit"], "Speicher-Auslastung", "%"),
        ("temp", temp, s["gw_temp_warn"], s["gw_temp_crit"], "Temperatur", "°C"),
    ):
        level = grade(value, warn, crit)
        levels[key] = level
        if alerts and level in ("warning", "critical"):
            emit("unifi", level, "gateway_load",
                 f"Router '{name}': {label} bei {value}{unit} - kann Latenzen/Ruckler verursachen",
                 device_name=name, floor=floor, detail={key: value}, ts=now,
                 cooldown_key=(mac, f"gw_{key}"), cooldown=s["event_cooldown_seconds"])

    if alerts:
        _check_reboot(name, mac, uptime, s, now, floor)
    elif uptime is not None and num(uptime) is not None:
        _last_uptime[mac] = num(uptime)

    state.gateway_health.update({
        "ts": now, "name": name, "mac": mac, "cpu": cpu, "mem": mem, "temp": temp, "uptime": uptime,
        "levels": {**state.gateway_health.get("levels", {}), **levels},
    })


def check_health(health: list[dict], s: dict, now: float, alerts: bool = True) -> None:
    """WAN-Grundabfrage am Gateway: Internet-Latenz und Status der WAN-/Internet-Subsysteme.
    Schreibt zusätzlich einen Eintrag in wan_context (Quelle unifi_gateway)."""
    cooldown = s["event_cooldown_seconds"]
    www = next((h for h in health if h.get("subsystem") == "www"), None)
    wan = next((h for h in health if h.get("subsystem") == "wan"), None)
    latency = www.get("latency") if www else None
    wan_status = wan.get("status") if wan else None
    www_status = www.get("status") if www else None

    latency_level = grade(latency, s["wan_latency_ms_warn"], s["wan_latency_ms_crit"])
    if alerts and latency_level in ("warning", "critical"):
        emit("unifi", latency_level, "wan_latency",
             f"Internet-Latenz am Gateway erhöht: {latency} ms (Warnung ab {s['wan_latency_ms_warn']} ms)",
             device_name="Gateway", detail={"latency_ms": latency}, ts=now,
             cooldown_key=("health", "wan_latency"), cooldown=cooldown)

    for label, status_value in (("WAN", wan_status), ("Internet", www_status)):
        if alerts and status_value and status_value not in ("ok", "unknown"):
            emit("unifi", "critical", "wan_status", f"{label}-Subsystem meldet Status '{status_value}'",
                 device_name="Gateway", detail={"status": status_value}, ts=now,
                 cooldown_key=("health", f"status_{label}"), cooldown=cooldown)

    state.gateway_health.update({
        "ts": now, "wan_latency_ms": latency, "wan_status": wan_status, "www_status": www_status,
        "levels": {**state.gateway_health.get("levels", {}), "wan_latency": latency_level},
    })
    if www or wan:
        up = None
        if wan_status or www_status:
            up = (wan_status in (None, "ok", "unknown")) and (www_status in (None, "ok", "unknown"))
        repo_wan_context.insert("unifi_gateway", ts=now, up=up, latency_ms=num(latency))
