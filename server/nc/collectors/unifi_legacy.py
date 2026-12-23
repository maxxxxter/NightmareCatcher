"""UniFi-Abfrage aus v1.4 (Ports, Geräte-Status, WLAN-Funk, Gateway, WAN-Grundabfrage,
Controller-Log, Roaming), umgezogen in die 2.0-Struktur.

Paket P2 ersetzt dieses Modul durch einzelne Collector-Module mit dem
Hybrid-Adapter. Bis dahin bleibt das Verhalten von v1.4 erhalten - ohne
Speedtest und Speedmeter (liegen jetzt beim Speed-Monitor).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Optional

from ncommon.floors import guess_floor

from nc.core import state
from nc.core.events import emit
from nc.core.grading import grade
from nc.core.registry import register_loop
from nc.db import repo_unifi, repo_wan_context
from nc.settings import store as settings
from nc.unifi.session import ensure_client

log = logging.getLogger("nc.collectors.unifi")

GATEWAY_TYPES = ("ugw", "udm", "uxg")

# Schlüsselwörter, nach denen die Controller-Logs durchsucht werden.
LOG_KEYWORDS = (
    "disconnect", "lost contact", "restart", "reboot", "radar", "dfs",
    "channel", "wan", "offline", "upgrade", "stp", "loop", "blocked",
    "poweroff", "isolated",
)
WIFI_LOG_HINTS = ("radar", "dfs", "channel", "wireless", "wlan", "roam")

ROAM_PINGPONG_COUNT = 4          # ab so vielen AP-Wechseln ...
ROAM_PINGPONG_WINDOW = 600       # ... innerhalb dieses Fensters (s) wird gewarnt

_last_port_stats: dict[tuple, dict] = {}
_seen_log_ids: set[str] = set()
_last_device_names: dict[str, str] = {}
_device_names_loaded = False
_client_ap: dict[str, str] = {}
_client_roams: dict[str, deque] = {}


def reset() -> None:
    """Für Tests."""
    global _device_names_loaded, _seen_log_ids
    _last_port_stats.clear()
    _seen_log_ids = set()
    _last_device_names.clear()
    _device_names_loaded = False
    _client_ap.clear()
    _client_roams.clear()


def _float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def check_gateway(dev: dict, s: dict, now: float, floor: Optional[str], alerts: bool = True) -> None:
    """CPU, Speicher, Temperatur und Neustart des Gateways."""
    name = dev.get("name") or dev.get("model") or dev.get("mac", "Gateway")
    mac = dev.get("mac", "gateway")
    stats = dev.get("system-stats") or {}
    cpu, mem = _float(stats.get("cpu")), _float(stats.get("mem"))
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
        repo_wan_context.insert("unifi_gateway", ts=now, up=up, latency_ms=_float(latency))


def handle_rename(mac: str, old_name: str, new_name: str, floor_entries: dict, now: float) -> None:
    """Umbenennung im Controller übernehmen; automatische Stockwerk-Zuordnung nachziehen."""
    entry = floor_entries.get(mac)
    floor_note = ""
    if entry and entry.get("source") == "auto":
        guessed = guess_floor(new_name)
        if guessed and guessed != entry.get("floor"):
            repo_unifi.set_floor(mac, guessed, source="auto")
            entry["floor"] = guessed
            floor_note = f" - Stockwerk-Zuordnung automatisch auf {guessed} aktualisiert"
    emit("unifi", "info", "device_renamed", f"Gerät umbenannt: '{old_name}' → '{new_name}'{floor_note}",
         device_name=new_name, floor=(entry or {}).get("floor") or None,
         detail={"mac": mac, "old_name": old_name}, ts=now)
    log.info("UniFi-Gerät umbenannt: '%s' -> '%s'%s", old_name, new_name, floor_note)


def check_roaming(clients: list[dict], device_names: dict[str, str], s: dict, now: float) -> None:
    """AP-Wechsel der WLAN-Clients; häufige Wechsel (Ping-Pong) erzeugen eine Warnung."""
    for c in clients:
        if c.get("is_wired"):
            continue
        mac, ap_mac = c.get("mac"), c.get("ap_mac")
        if not mac or not ap_mac:
            continue
        prev_ap = _client_ap.get(mac)
        _client_ap[mac] = ap_mac
        if prev_ap is None or prev_ap == ap_mac:
            continue
        client_name = c.get("name") or c.get("hostname") or mac
        old_ap = device_names.get(prev_ap, prev_ap)
        new_ap = device_names.get(ap_mac, ap_mac)
        roams = _client_roams.setdefault(mac, deque(maxlen=20))
        roams.append(now)
        recent = [t for t in roams if now - t <= ROAM_PINGPONG_WINDOW]
        if len(recent) >= ROAM_PINGPONG_COUNT:
            emit("unifi", "warning", "wifi_roaming",
                 f"Ping-Pong-Roaming: '{client_name}' wechselte {len(recent)}x in "
                 f"{ROAM_PINGPONG_WINDOW // 60} min den Access Point (zuletzt '{old_ap}' → '{new_ap}') - "
                 f"typische Ursache für Verbindungsabbrüche",
                 device_name=client_name, detail={"mac": mac, "roams": len(recent)}, ts=now,
                 cooldown_key=(mac, "roam_pingpong"), cooldown=s["event_cooldown_seconds"])
        else:
            emit("unifi", "info", "wifi_roaming",
                 f"'{client_name}' wechselte den Access Point: '{old_ap}' → '{new_ap}'",
                 device_name=client_name, detail={"mac": mac}, ts=now)


def scan_controller_logs(ctrl_events: list[dict], alarms: list[dict], now: float, include_wifi: bool = True) -> None:
    """Controller-Log und Alarme nach Fehlerquellen durchsuchen (dedupliziert per Log-ID)."""
    global _seen_log_ids
    if len(_seen_log_ids) > 10000:
        _seen_log_ids = set()
    for entry, severity, category in (
        [(e, "warning", "controller_log") for e in ctrl_events]
        + [(a, "critical", "controller_alarm") for a in alarms]
    ):
        eid = entry.get("_id")
        if not eid or eid in _seen_log_ids:
            continue
        _seen_log_ids.add(eid)
        text = f"{entry.get('key', '')} {entry.get('msg', '')}".lower()
        if category == "controller_log" and not any(kw in text for kw in LOG_KEYWORDS):
            continue
        if not include_wifi and (entry.get("ap_name") or entry.get("ap") or any(h in text for h in WIFI_LOG_HINTS)):
            continue
        device = (entry.get("sw_name") or entry.get("ap_name") or entry.get("gw_name")
                  or entry.get("hostname") or "UniFi")
        entry_ts = entry.get("time")
        ts = entry_ts / 1000 if isinstance(entry_ts, (int, float)) and entry_ts > 1e12 else now
        msg = entry.get("msg") or entry.get("key") or "Unbekannter Log-Eintrag"
        emit("unifi", severity, category, f"UniFi-Log: {msg}", device_name=device,
             detail={"key": entry.get("key"), "id": eid}, ts=ts)


def _check_radios(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float) -> None:
    cooldown = s["event_cooldown_seconds"]
    for radio in (dev.get("radio_table_stats") or []):
        radio_name = radio.get("name") or radio.get("radio") or "?"
        satisfaction = radio.get("satisfaction")
        cu_total = radio.get("cu_total")
        # -1 bedeutet bei UniFi "keine Daten/keine Clients", nicht "schlecht"
        if satisfaction is not None and satisfaction >= 0:
            level = grade(satisfaction, s["wifi_satisfaction_warn"], s["wifi_satisfaction_crit"], higher_is_bad=False)
            if level in ("warning", "critical"):
                text = "Zufriedenheit nur" if level == "critical" else "Zufriedenheit"
                emit("unifi", level, "wifi_quality", f"WLAN-Funk {radio_name} an '{name}': {text} {satisfaction}%",
                     device_name=name, floor=floor, detail={"radio": radio_name, "satisfaction": satisfaction},
                     ts=now, cooldown_key=(mac, radio_name, "wifi_quality"), cooldown=cooldown)
        if cu_total is not None:
            level = grade(cu_total, s["wifi_cu_warn"], s["wifi_cu_crit"])
            if level in ("warning", "critical"):
                emit("unifi", level, "wifi_congestion", f"WLAN-Funk {radio_name} an '{name}': Kanalauslastung {cu_total}%",
                     device_name=name, floor=floor, detail={"radio": radio_name, "cu_total": cu_total},
                     ts=now, cooldown_key=(mac, radio_name, "wifi_congestion"), cooldown=cooldown)


def _check_ports(dev: dict, name: str, mac: str, floor: Optional[str], s: dict, now: float) -> None:
    for port in (dev.get("port_table") or []):
        if not port.get("up"):
            continue
        key = (mac, port.get("port_idx"))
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
                 f"Port {port.get('port_idx')} an '{name}': +{d_err} Fehler, +{d_drop} Drops seit letzter Prüfung",
                 device_name=name, floor=floor,
                 detail={"port_idx": port.get("port_idx"), "d_err": d_err, "d_drop": d_drop}, ts=now)


def process_devices(devices: list[dict], s: dict, now: float) -> None:
    """Auswertung der Geräteliste (synchron, läuft im Thread)."""
    global _device_names_loaded
    floor_entries = repo_unifi.floor_entries()
    if not _device_names_loaded:
        # Bekannte Namen aus der DB, damit Umbenennungen auch nach Neustart erkannt werden.
        _last_device_names.update(repo_unifi.latest_names())
        _device_names_loaded = True

    for dev in devices:
        mac = dev.get("mac", "unknown")
        name = dev.get("name") or dev.get("model") or mac
        dtype = dev.get("type")
        dev_state = dev.get("state")

        old_name = _last_device_names.get(mac)
        if old_name is not None and old_name != name:
            handle_rename(mac, old_name, name, floor_entries, now)
        _last_device_names[mac] = name

        entry = floor_entries.get(mac)
        if entry is None:
            guessed = guess_floor(name)
            if guessed:
                repo_unifi.set_floor(mac, guessed, source="auto")
                entry = floor_entries[mac] = {"floor": guessed, "source": "auto"}
        floor = (entry or {}).get("floor") or None

        repo_unifi.upsert_device(now, mac, name, dtype, dev_state, dev)

        if s["monitor_ports"]:
            if dev_state is not None and dev_state != 1:
                emit("unifi", "critical", "device_offline",
                     f"UniFi-Gerät '{name}' ist nicht im Status 'online' (state={dev_state})",
                     device_name=name, floor=floor, detail={"state": dev_state}, ts=now,
                     cooldown_key=(mac, "device_offline"), cooldown=s["event_cooldown_seconds"])
            _check_ports(dev, name, mac, floor, s, now)
        if dtype in GATEWAY_TYPES:
            check_gateway(dev, s, now, floor, alerts=s["monitor_gateway"])
        if dtype == "uap" and s["monitor_wifi"]:
            _check_radios(dev, name, mac, floor, s, now)


async def poll_once(client, s: dict) -> None:
    devices = await client.get_devices()
    now = time.time()
    await asyncio.to_thread(process_devices, devices, s, now)
    try:
        health = await client.get_health()
        await asyncio.to_thread(check_health, health, s, now, s["monitor_wan"])
    except Exception as e:  # noqa: BLE001
        log.debug("Health-Abfrage fehlgeschlagen: %s", e)
    if s["monitor_controller_logs"]:
        try:
            ctrl_events = await client.get_events(limit=100)
            alarms = await client.get_alarms()
            await asyncio.to_thread(scan_controller_logs, ctrl_events, alarms, now, s["monitor_wifi"])
        except Exception as e:  # noqa: BLE001
            log.debug("Log-/Alarm-Abfrage fehlgeschlagen: %s", e)
    if s["monitor_wifi"]:
        try:
            clients = await client.get_clients()
            await asyncio.to_thread(check_roaming, clients, dict(_last_device_names), s, now)
        except Exception as e:  # noqa: BLE001
            log.debug("Client-Abfrage fehlgeschlagen: %s", e)


@register_loop("unifi_poll")
async def unifi_poll_loop() -> None:
    while True:
        s = settings.get_all(mask_secrets=False)
        client = await ensure_client(s)
        if client is None:
            await asyncio.sleep(5)
            continue
        try:
            await poll_once(client, s)
        except Exception as e:  # noqa: BLE001
            log.warning("UniFi-Abfrage fehlgeschlagen: %s", e)
        await asyncio.sleep(s["unifi_poll_interval_seconds"])
