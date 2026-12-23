"""Gateway: CPU, Speicher, Temperatur, Neustart; WAN-Grundabfrage aus ``stat/health`` (F6)."""
from __future__ import annotations

from typing import Optional

from nc.collectors._util import num
from nc.core import state
from nc.core.events import emit
from nc.core.grading import grade
from nc.db import repo_wan_context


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

    if alerts and uptime is not None and uptime < s["unifi_poll_interval_seconds"] * 3:
        emit("unifi", "critical", "gateway_reboot",
             f"Router '{name}' wurde vor kurzem neu gestartet (Uptime {uptime} s) - "
             f"erklärt Verbindungsabbrüche zu diesem Zeitpunkt",
             device_name=name, floor=floor, detail={"uptime": uptime}, ts=now,
             cooldown_key=(mac, "gw_reboot"), cooldown=s["event_cooldown_seconds"])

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
