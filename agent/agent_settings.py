"""Einstellungs-Speicher des Agenten.

Alle Einstellungen liegen in einer SQLite-Datenbank (agent.db) neben dem
Programm. Eine vorhandene config.yaml wird beim ersten Start einmalig
importiert und danach als .imported.bak gesichert.

Die Regeln teilt sich der Agent seit 2.0 mit dem Server (ncommon.settings_store):
Werte, die nie manuell geändert wurden, folgen bei Updates automatisch der
aktuellen Empfehlung; manuell geänderte Werte bleiben erhalten; leere Eingaben
überschreiben keine sinnvolle Voreinstellung. Ein leeres Token-Feld behält das
gespeicherte Token (Löschen über ``clear_token``).
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import socket
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Optional

from ncommon import settings_store
from ncommon.floors import FLOOR_LABELS

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).parent  # neben der EXE
else:
    BASE_DIR = Path(__file__).parent

DB_PATH = BASE_DIR / "agent.db"
YAML_PATH = BASE_DIR / "config.yaml"

THEMES = ("unifi", "hell", "radler")
FLOORS = list(FLOOR_LABELS)

DEFAULTS: dict = {
    "device_name": socket.gethostname(),
    "floor": "EG",
    "server_url": "http://192.168.1.78:8000",
    "report_interval_seconds": 10,
    "ping_count": 8,
    "gateway": "192.168.1.1",
    "floor_switch": "",
    "internet": "1.1.1.1, 8.8.8.8",
    "loss_percent_trigger": 1.0,
    "jitter_ms_trigger": 10.0,
    "traceroute_on_anomaly": True,
    # neu in 2.0
    "agent_token": "",
    "theme": "unifi",
}
SECRET_KEYS = ("agent_token",)
_MODIFIED_KEY = settings_store.MODIFIED_KEY  # Kompatibilität

_conn: Optional[sqlite3.Connection] = None
_kv: Optional[settings_store.SQLiteKV] = None
_lock = threading.Lock()


def _store() -> settings_store.SQLiteKV:
    global _conn, _kv
    if _kv is None or _conn is None:
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _kv = settings_store.SQLiteKV(_conn, _lock)
    return _kv


def _reset_connection() -> None:
    """Für Tests: nächste Abfrage öffnet DB_PATH neu."""
    global _conn, _kv
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
    _conn = None
    _kv = None


def _read_yaml() -> dict:
    """Werte aus einer alten config.yaml (leer, wenn keine da ist)."""
    if not YAML_PATH.exists():
        return {}
    try:
        import yaml
        raw = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    agent = raw.get("agent", {}) or {}
    targets = raw.get("targets", {}) or {}
    anomaly = raw.get("anomaly", {}) or {}
    internet = targets.get("internet")
    imported = {
        "device_name": agent.get("device_name"),
        "floor": agent.get("floor"),
        "server_url": agent.get("server_url"),
        "report_interval_seconds": agent.get("report_interval_seconds"),
        "ping_count": agent.get("ping_count"),
        "agent_token": agent.get("agent_token"),
        "gateway": targets.get("gateway"),
        "floor_switch": targets.get("floor_switch"),
        "internet": ", ".join(internet) if isinstance(internet, list) else internet,
        "loss_percent_trigger": anomaly.get("loss_percent_trigger"),
        "jitter_ms_trigger": anomaly.get("jitter_ms_trigger"),
        "traceroute_on_anomaly": anomaly.get("traceroute_on_anomaly"),
    }
    return {k: v for k, v in imported.items() if v is not None}


def init() -> None:
    """Beim Programmstart aufrufen: legt fehlende Werte an, importiert beim
    allerersten Start eine alte config.yaml und gleicht nicht manuell
    geänderte Werte mit der aktuellen Empfehlung ab."""
    kv = _store()
    seed: dict = {}
    if not kv.has(settings_store.MODIFIED_KEY):
        seed = _read_yaml()
        if seed:
            try:
                YAML_PATH.rename(YAML_PATH.with_suffix(".yaml.imported.bak"))
            except OSError:
                pass
    settings_store.bootstrap(kv, DEFAULTS, seed=seed)


def load() -> dict:
    kv = _store()
    s = {key: kv.get(key, default) for key, default in DEFAULTS.items()}
    if s.get("theme") not in THEMES:
        s["theme"] = DEFAULTS["theme"]
    return s


def save(partial: dict) -> list[str]:
    """Übernimmt geänderte Werte; gibt die gespeicherten Schlüssel zurück."""
    clean = dict(partial)
    if "theme" in clean and clean["theme"] not in THEMES:
        clean.pop("theme")
    return settings_store.apply_update(_store(), DEFAULTS, clean, secret_keys=SECRET_KEYS)


def clear_token() -> None:
    kv = _store()
    kv.set("agent_token", "")
    modified = settings_store.get_modified(kv)
    modified.discard("agent_token")
    settings_store.save_modified(kv, modified)


def to_agent_cfg(s: dict) -> dict:
    """Baut die vom Messkern (agent.AgentCore) erwartete Struktur."""
    internet = [ip.strip() for ip in str(s["internet"]).split(",") if ip.strip()]
    return {
        "agent": {
            "device_name": s["device_name"],
            "floor": s["floor"],
            "server_url": str(s["server_url"]).rstrip("/"),
            "report_interval_seconds": int(s["report_interval_seconds"]),
            "ping_count": int(s["ping_count"]),
            "agent_token": str(s.get("agent_token") or ""),
        },
        "targets": {
            "gateway": s["gateway"],
            "floor_switch": s["floor_switch"],
            "internet": internet,
        },
        "anomaly": {
            "loss_percent_trigger": float(s["loss_percent_trigger"]),
            "jitter_ms_trigger": float(s["jitter_ms_trigger"]),
            "traceroute_on_anomaly": bool(s["traceroute_on_anomaly"]),
        },
    }
