"""Gemeinsame Logik für Einstellungen mit "Empfehlung folgen".

Server und Agent speichern Einstellungen als Schlüssel/Wert (JSON) in SQLite.
Für beide gilt:
- Werte, die nie manuell geändert wurden, folgen bei Updates automatisch der
  aktuellen Empfehlung (Default).
- Manuell geänderte Werte bleiben dauerhaft erhalten.
- Leere Eingaben überschreiben keine sinnvolle Voreinstellung.

Der Speicher selbst wird als KVBackend übergeben (get/set/has), damit Server
(eigene DB-Schicht) und Agent (agent.db) dieselbe Logik nutzen können.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Iterable, Optional, Protocol

MODIFIED_KEY = "_user_modified_keys"


class KVBackend(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...
    def set(self, key: str, value: Any) -> None: ...
    def has(self, key: str) -> bool: ...


class SQLiteKV:
    """Einfacher KV-Speicher in einer Tabelle settings(key, value JSON)."""

    def __init__(self, conn: sqlite3.Connection, lock: Optional[threading.Lock] = None):
        self._conn = conn
        self._lock = lock or threading.Lock()
        with self._lock:
            self._conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self._conn.commit()

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
            self._conn.commit()

    def has(self, key: str) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone() is not None


def is_empty_input(value: Any, default: Any) -> bool:
    """True, wenn die Eingabe eine sinnvolle Voreinstellung nicht überschreiben darf."""
    if value is None and not isinstance(default, str):
        return True
    if value == "" and default != "":
        return True
    return False


def get_modified(kv: KVBackend) -> set:
    return set(kv.get(MODIFIED_KEY, []) or [])


def save_modified(kv: KVBackend, modified: Iterable[str]) -> None:
    kv.set(MODIFIED_KEY, sorted(set(modified)))


def bootstrap(kv: KVBackend, defaults: dict, seed: Optional[dict] = None,
              protect_on_first_run_except: Iterable[str] = ()) -> None:
    """Beim Programmstart: fehlende Werte anlegen (aus seed oder Default),
    beim allerersten Lauf abweichende Werte als manuell markieren und danach
    alle nicht manuell geänderten Werte auf die aktuelle Empfehlung setzen."""
    seed = seed or {}
    for key, default in defaults.items():
        if not kv.has(key):
            kv.set(key, seed.get(key, default))

    if not kv.has(MODIFIED_KEY):
        skip = set(protect_on_first_run_except)
        modified = {
            key for key, default in defaults.items()
            if key not in skip and kv.get(key, default) != default
        }
        save_modified(kv, modified)

    modified = get_modified(kv)
    for key, default in defaults.items():
        if key not in modified and kv.get(key, default) != default:
            kv.set(key, default)


def apply_update(kv: KVBackend, defaults: dict, partial: dict,
                 secret_keys: Iterable[str] = ()) -> list[str]:
    """Übernimmt geänderte Werte und pflegt die Merkliste. Gibt die
    tatsächlich gespeicherten Schlüssel zurück."""
    secrets = set(secret_keys)
    modified = get_modified(kv)
    changed: list[str] = []
    for key, value in partial.items():
        if key not in defaults:
            continue
        default = defaults[key]
        if key in secrets and (value is None or value == ""):
            continue  # leeres Passwort-Feld behält das gespeicherte Passwort
        if is_empty_input(value, default):
            continue
        kv.set(key, value)
        changed.append(key)
        if value == default:
            modified.discard(key)
        else:
            modified.add(key)
    save_modified(kv, modified)
    return changed
