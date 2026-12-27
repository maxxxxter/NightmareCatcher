"""MQTT mit Home-Assistant-Discovery, ohne zusätzliche Bibliothek.

Ein schlanker MQTT-3.1.1-Client (CONNECT, PUBLISH QoS 0, DISCONNECT) genügt, weil
NightmareCatcher nur veröffentlicht. Je Durchgang wird kurz verbunden, alles
gesendet und wieder getrennt; so braucht es keinen Hintergrund-Thread.

Themen (Präfix = mqtt_topic_prefix, Standard "nightmarecatcher"):
- <präfix>/availability   "online" | "offline" (retained)
- <präfix>/state          JSON mit status, open_incidents, last_event, areas (retained)
- <präfix>/notification   JSON jeder verschickten Benachrichtigung (nicht retained)
- homeassistant/<komponente>/nightmarecatcher/<objekt>/config   Discovery (retained)
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import struct
import time

from ncommon.categories import AREAS, CATEGORIES
from ncommon.version import APP_VERSION

from nc.core.registry import register_loop, register_shutdown
from nc.db import repo_events, repo_incidents
from nc.notify import policy
from nc.settings import store as settings

log = logging.getLogger("nc.notify.mqtt")

STATE_INTERVAL = 60                 # Ersatzwert, falls mqtt_interval_seconds fehlt
RECENT_SECONDS = 900
TIMEOUT = 10.0
DISCOVERY_PREFIX = "homeassistant"
NODE_ID = "nightmarecatcher"

CONNACK_ERRORS = {1: "Protokollversion abgelehnt", 2: "Client-ID abgelehnt", 3: "Broker nicht verfügbar",
                  4: "Nutzer oder Passwort falsch", 5: "nicht berechtigt"}


class MqttError(RuntimeError):
    pass


def _str(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def _remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _packet(header: int, body: bytes) -> bytes:
    return bytes([header]) + _remaining_length(len(body)) + body


def connect_packet(client_id: str, username: str = "", password: str = "", keepalive: int = 30) -> bytes:
    flags = 0x02  # clean session
    payload = _str(client_id)
    if username:
        flags |= 0x80
        payload += _str(username)
        if password:
            flags |= 0x40
            payload += _str(password)
    return _packet(0x10, _str("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive) + payload)


def publish_packet(topic: str, payload: bytes, retain: bool = False) -> bytes:
    return _packet(0x30 | (0x01 if retain else 0), _str(topic) + payload)


DISCONNECT = b"\xe0\x00"


class Publisher:
    """Kurzlebige Verbindung: with Publisher(s) as p: p.publish(...)"""

    def __init__(self, s: dict, client_id: str | None = None):
        self.host = s["mqtt_host"]
        self.port = int(s["mqtt_port"])
        self.username = s["mqtt_username"] or ""
        self.password = s["mqtt_password"] or ""
        self.client_id = client_id or f"{NODE_ID}-{int(time.time() * 1000) % 10**8}"
        self.sock: socket.socket | None = None

    def __enter__(self) -> Publisher:
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=TIMEOUT)
            self.sock.sendall(connect_packet(self.client_id, self.username, self.password))
            ack = self._recv_exact(4)
        except OSError as e:
            self._close()
            raise MqttError(f"Broker {self.host}:{self.port} nicht erreichbar: {e}") from e
        if ack[0] != 0x20:
            self._close()
            raise MqttError("Broker antwortet nicht wie erwartet (kein CONNACK)")
        if ack[3] != 0:
            self._close()
            raise MqttError(f"Broker lehnt ab: {CONNACK_ERRORS.get(ack[3], f'Code {ack[3]}')}")
        return self

    def _recv_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise OSError("Verbindung vom Broker getrennt")
            data += chunk
        return data

    def publish(self, topic: str, payload, retain: bool = False) -> None:
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload, ensure_ascii=False)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        try:
            self.sock.sendall(publish_packet(topic, payload, retain))
        except OSError as e:
            raise MqttError(f"Senden an den Broker fehlgeschlagen: {e}") from e

    def _close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def __exit__(self, *exc) -> None:
        try:
            if self.sock:
                self.sock.sendall(DISCONNECT)
        except OSError:
            pass
        self._close()


# --- Inhalte -------------------------------------------------------------------

def prefix(s: dict) -> str:
    return (s["mqtt_topic_prefix"] or NODE_ID).strip("/")


LEVEL_OF = {"critical": "critical", "warning": "warning", "info": "ok"}


def build_state(s: dict, now: float | None = None) -> dict:
    """Heimnetz-Zustand für Home Assistant: schlimmste Schwere der letzten 15 Minuten
    je Bereich, offene Störungsfälle, letztes Ereignis."""
    now = now or time.time()
    recent = [e for e in repo_events.since(now - RECENT_SECONDS, live_only=True)
              if e.get("category") not in policy.NEVER_NOTIFY
              and policy.event_qualifies(e, {**s, "notify_min_severity": "info"})]
    areas = {a: "ok" for a in AREAS if a not in ("user", "system")}
    for e in recent:
        area = CATEGORIES.get(e["category"], {}).get("area")
        if area in areas:
            areas[area] = LEVEL_OF[policy.worst([_sev(areas[area]), e["severity"]])]
    open_incidents = repo_incidents.list_open()
    # offene Störungen mit ihrer echten Stufe wie in der Übersicht (engine.incident_level)
    from nc.diagnosis.engine import open_incident_levels    # spät: Diagnose zieht viele Module nach
    inc_levels = open_incident_levels(open_incidents)
    levels = list(areas.values()) + list(inc_levels.values())
    status = LEVEL_OF[policy.worst(_sev(lv) for lv in levels)] if levels else "ok"
    last = max(recent, key=lambda e: e["ts"]) if recent else None
    return {
        "status": status,
        "problem": status != "ok",
        "open_incidents": len(open_incidents),
        "incident_title": open_incidents[0]["title"] if open_incidents else "",
        "last_event": (last["message"] if last else "")[:250],
        "last_event_ts": last["ts"] if last else None,
        "areas": areas,
        "ts": now,
        "version": APP_VERSION,
    }


def _sev(level: str) -> str:
    return {"ok": "info"}.get(level, level)


def discovery_messages(s: dict) -> list[tuple[str, dict]]:
    p = prefix(s)
    device = {"identifiers": [NODE_ID], "name": "NightmareCatcher", "manufacturer": "NightmareCatcher",
              "model": "Heimnetz-Diagnose", "sw_version": APP_VERSION}
    base = {"state_topic": f"{p}/state", "availability_topic": f"{p}/availability", "device": device}
    out: list[tuple[str, dict]] = []

    def add(component: str, obj: str, name: str, template: str, **extra) -> None:
        cfg = {**base, "name": name, "unique_id": f"{NODE_ID}_{obj}", "object_id": f"{NODE_ID}_{obj}",
               "value_template": template, **extra}
        out.append((f"{DISCOVERY_PREFIX}/{component}/{NODE_ID}/{obj}/config", cfg))

    add("sensor", "status", "Heimnetz-Status", "{{ value_json.status }}", icon="mdi:lan")
    add("binary_sensor", "problem", "Heimnetz-Problem", "{{ 'ON' if value_json.problem else 'OFF' }}",
        device_class="problem")
    add("sensor", "open_incidents", "Offene Störungen", "{{ value_json.open_incidents }}",
        state_class="measurement", icon="mdi:alert-circle-outline")
    add("sensor", "incident", "Aktuelle Störung", "{{ value_json.incident_title }}", icon="mdi:stethoscope")
    add("sensor", "last_event", "Letzte Auffälligkeit", "{{ value_json.last_event }}", icon="mdi:message-alert")
    for area, label in AREAS.items():
        if area in ("user", "system"):
            continue
        add("sensor", f"area_{area}", f"Bereich {label}", f"{{{{ value_json.areas.{area} }}}}",
            icon="mdi:traffic-light")
    return out


# --- Veröffentlichen -------------------------------------------------------------

_discovery_sent_for: tuple | None = None
_last_error: str | None = None
_last_ok_ts: float | None = None


def _discovery_key(s: dict) -> tuple:
    return (s["mqtt_host"], s["mqtt_port"], prefix(s), bool(s["mqtt_ha_discovery"]))


def publish_state(s: dict, force_discovery: bool = False) -> dict:
    """Ein Durchgang: Verfügbarkeit, ggf. Discovery, Zustand."""
    global _discovery_sent_for, _last_error, _last_ok_ts
    state = build_state(s)
    try:
        with Publisher(s) as pub:
            key = _discovery_key(s)
            if s["mqtt_ha_discovery"] and (force_discovery or _discovery_sent_for != key):
                for topic, cfg in discovery_messages(s):
                    pub.publish(topic, cfg, retain=True)
            pub.publish(f"{prefix(s)}/availability", "online", retain=True)
            pub.publish(f"{prefix(s)}/state", state, retain=True)
            _discovery_sent_for = key
    except MqttError as e:
        _last_error = str(e)
        raise
    _last_error, _last_ok_ts = None, time.time()
    return state


def publish_notification(s: dict, msg) -> None:
    from nc.notify.channels import webhook_payload
    with Publisher(s) as pub:
        pub.publish(f"{prefix(s)}/notification", webhook_payload(msg))


def publish_offline(s: dict) -> None:
    with Publisher(s) as pub:
        pub.publish(f"{prefix(s)}/availability", "offline", retain=True)


def status() -> dict:
    return {"last_ok_ts": _last_ok_ts, "last_error": _last_error, "discovery_sent": _discovery_sent_for is not None}


def reset() -> None:
    global _discovery_sent_for, _last_error, _last_ok_ts
    _discovery_sent_for, _last_error, _last_ok_ts = None, None, None


@register_loop("notify_mqtt")
async def mqtt_loop() -> None:
    logged_error = None
    while True:
        s = settings.get_all(mask_secrets=False)
        if s["mqtt_enabled"] and s["mqtt_host"]:
            try:
                await asyncio.to_thread(publish_state, s)
                logged_error = None
            except MqttError as e:
                if str(e) != logged_error:      # gleiche Meldung nicht jede Minute loggen
                    log.warning("MQTT: %s", e)
                    logged_error = str(e)
        await asyncio.sleep(max(10, int(s.get("mqtt_interval_seconds") or STATE_INTERVAL)))


@register_shutdown
async def mqtt_offline() -> None:
    s = settings.get_all(mask_secrets=False)
    if s["mqtt_enabled"] and s["mqtt_host"] and _last_ok_ts:
        try:
            await asyncio.wait_for(asyncio.to_thread(publish_offline, s), timeout=TIMEOUT)
        except Exception as e:  # noqa: BLE001
            log.info("MQTT offline-Meldung nicht gesendet: %s", e)
