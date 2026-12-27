"""Einstellungen lesen und schreiben (DB-Tabelle settings, mit Cache).

config.yaml befüllt die DB nur beim allerersten Start. Danach gilt:
- nicht manuell geänderte Werte folgen der aktuellen Empfehlung (Updates),
- manuell geänderte Werte bleiben,
- leere Eingaben überschreiben keine Empfehlung, leere Passwörter kein Passwort,
- jeder Wert wird gegen das Schema geprüft (update wirft SettingsError).
"""
from __future__ import annotations

import threading
from typing import Any, Optional

from ncommon import settings_store as ss

from nc.core.config import Config
from nc.db import repo_settings
from nc.settings.schema import BY_KEY, DEFAULTS, SECRET_KEYS, THRESHOLD_KEYS, coerce

_backend = repo_settings.Backend()
_cache: Optional[dict] = None
_cache_lock = threading.Lock()


class SettingsError(ValueError):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))


def _invalidate() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def seed_from_bootstrap(cfg: Config) -> None:
    """Beim Start: fehlende Werte anlegen (beim ersten Start aus config.yaml),
    nicht geänderte Werte der Empfehlung angleichen."""
    seed = {
        "unifi_enabled": cfg.unifi.enabled,
        "unifi_controller_url": cfg.unifi.controller_url,
        "unifi_username": cfg.unifi.username,
        "unifi_password": cfg.unifi.password,
        "unifi_site": cfg.unifi.site,
        "unifi_verify_ssl": cfg.unifi.verify_ssl,
        "unifi_poll_interval_seconds": cfg.unifi.poll_interval_seconds,
        "loss_percent_warn": cfg.thresholds.loss_percent_warn,
        "loss_percent_crit": cfg.thresholds.loss_percent_crit,
        "jitter_ms_warn": cfg.thresholds.jitter_ms_warn,
        "jitter_ms_crit": cfg.thresholds.jitter_ms_crit,
        "unifi_port_error_delta_warn": cfg.thresholds.unifi_port_error_delta_warn,
        "correlation_window_seconds": cfg.thresholds.correlation_window_seconds,
        "stale_after_seconds": cfg.thresholds.stale_after_seconds,
    }
    # Bestands-DB (v1.x/2.0) ohne Rollen-Schalter: Das war bisher immer ein Heimnetz-Server
    # mit Agenten - Server-Modul an lassen, damit Agenten und Handy nach dem Update weiter
    # verbinden. Neue Installationen starten in Stufe 1 (Konzept 2.1, Regel 2).
    upgrade_server = repo_settings.has(ss.MODIFIED_KEY) and not repo_settings.has("server_module_enabled")
    ss.bootstrap(_backend, DEFAULTS, seed, protect_on_first_run_except=THRESHOLD_KEYS)
    if upgrade_server:
        repo_settings.set("server_module_enabled", True)
        modified = ss.get_modified(_backend)
        modified.add("server_module_enabled")
        ss.save_modified(_backend, modified)
    _invalidate()


def get_all(mask_secrets: bool = True) -> dict:
    global _cache
    with _cache_lock:
        if _cache is None:
            _cache = {key: repo_settings.get(key, default) for key, default in DEFAULTS.items()}
        result = dict(_cache)
    if mask_secrets:
        for key in SECRET_KEYS:
            result[key] = bool(result[key])
    return result


def get(key: str) -> Any:
    """Einzelwert (unmaskiert)."""
    return get_all(mask_secrets=False)[key]


def get_recommended() -> dict:
    return {key: value for key, value in DEFAULTS.items() if key not in SECRET_KEYS}


def validate(partial: dict) -> dict:
    """Prüft alle bekannten Schlüssel; gibt die gewandelten Werte zurück oder wirft SettingsError.
    Unbekannte Schlüssel werden ignoriert (abwärtskompatibel)."""
    clean, errors = {}, {}
    for key, value in partial.items():
        if key not in BY_KEY:
            continue
        try:
            clean[key] = coerce(key, value)
        except ValueError as e:
            errors[key] = str(e)
    if errors:
        raise SettingsError(errors)
    return clean


def update(partial: dict) -> list[str]:
    """Übernimmt geprüfte Werte (alles oder nichts). Gibt die gespeicherten Schlüssel zurück."""
    clean = validate(partial)
    changed = ss.apply_update(_backend, DEFAULTS, clean, secret_keys=SECRET_KEYS)
    _invalidate()
    return changed


CLEAR_KEY = "_clear"


def validate_clear(keys: Any, partial: Optional[dict] = None) -> list[str]:
    """Prüft eine _clear-Liste: nur Geheimnis-Schlüssel, nicht gleichzeitig mit neuem Wert.
    Gibt die bereinigte Liste zurück oder wirft SettingsError."""
    if keys is None:
        return []
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise SettingsError({CLEAR_KEY: "Liste von Schlüsseln erwartet"})
    partial = partial or {}
    errors = {}
    for key in keys:
        if key not in SECRET_KEYS:
            errors[key] = ("Nur Geheimnisse (Passwörter, Tokens, Schlüssel) lassen sich leeren"
                           if key in BY_KEY else "Unbekannter Schlüssel")
        elif partial.get(key) not in (None, ""):
            errors[key] = "Gleichzeitig setzen und leeren ist nicht möglich"
    if errors:
        raise SettingsError(errors)
    return list(dict.fromkeys(keys))


def clear_secrets(keys: list[str]) -> list[str]:
    """Leert Geheimnisse (z. B. agent_token) - über update() unmöglich, weil "" dort
    "behalten" bedeutet. Der Schlüssel folgt danach wieder der Empfehlung (leer)."""
    keys = validate_clear(keys)
    if not keys:
        return []
    modified = ss.get_modified(_backend)
    for key in keys:
        repo_settings.set(key, DEFAULTS[key])
        modified.discard(key)
    ss.save_modified(_backend, modified)
    _invalidate()
    return keys


def invalidate_cache() -> None:
    _invalidate()
