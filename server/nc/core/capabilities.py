"""Ausbaustufen und Funktionsumfang (Konzept 2.1, Paket P11).

Einzige Stelle, die entscheidet, was in welcher Stufe geht. Oberfläche und
Pakete fragen hier nach, statt selbst auf ``server_module_enabled`` zu schauen.

Stufen:
- ``local``  (Stufe 1, ab Werk): bindet nur 127.0.0.1, keine Agenten, kein
  Zugriff von anderen Geräten. Lokaler Schutz über Sitzungs-Token (core.session).
- ``server`` (Stufe 2, Schalter ``server_module_enabled``): offen im Heimnetz,
  nimmt Agenten an, Zugangsschutz per Admin-Passwort/Agent-Token.

Funktionen haben je Stufe einen Status:
- ``full``         volle Funktion
- ``limited``      nutzbar, aber eingeschränkt; ``hint`` sagt, was mit Server besser wird
- ``unavailable``  technisch nur mit Server-Modul möglich (gesperrt)

Regel (Marc, 27.12.): Gesperrt wird nur, was ohne Server technisch nicht geht.

Python-Schnittstelle für andere Pakete:
    capabilities.stage()                 -> "local" | "server"
    capabilities.server_module_enabled() -> bool
    capabilities.status(feature_id)      -> "full" | "limited" | "unavailable"
    capabilities.is_available(feature_id)-> bool (alles außer "unavailable")
    capabilities.require(feature_id)     -> FastAPI-Abhängigkeit, 409 wenn gesperrt
    capabilities.snapshot()              -> dict wie GET /api/v2/meta/capabilities
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Optional

from fastapi import HTTPException

SETTING_KEY = "server_module_enabled"
STAGE_LOCAL = "local"
STAGE_SERVER = "server"
LOOPBACK_BIND = "127.0.0.1"

FULL = "full"
LIMITED = "limited"
UNAVAILABLE = "unavailable"

HINT_SERVER = "Volle Funktion mit Server-Modul"
HINT_REQUIRES = "Nur mit Server-Modul möglich"
ERROR_CODE = "server_module_required"


@dataclass(frozen=True)
class Feature:
    id: str
    label: str
    local: str                      # Status in Stufe 1
    server: str = FULL              # Status in Stufe 2
    local_hint: Optional[str] = None  # Erklärung in Stufe 1 (bei limited/unavailable)


# Reihenfolge = Anzeige-Reihenfolge. Neue Funktionen nur hier ergänzen.
FEATURES: tuple[Feature, ...] = (
    # Hart an Stufe 2 gebunden (Konzept 2.1, "Was in welcher Stufe geht")
    Feature("agents", "Weitere Agenten und Befehlskanal", UNAVAILABLE,
            local_hint="Andere PCs können nur an einen Heimnetz-Server melden."),
    Feature("remote_access", "Zugriff von anderen Geräten (Handy, Browser)", UNAVAILABLE,
            local_hint="Ohne Server-Modul ist die Oberfläche nur an diesem PC erreichbar."),
    Feature("reports_24_7", "Berichte und Alarme rund um die Uhr", UNAVAILABLE,
            local_hint="Ohne Server-Modul wird nur gemeldet, solange die App läuft."),
    # Lokal eingeschränkt, mit Server voll
    Feature("diagnosis", "Diagnose", LIMITED,
            local_hint="Lokal: dieser PC und UniFi. Etagenvergleich mit Server-Modul."),
    Feature("device_watch", "Geräte-Wächter", LIMITED,
            local_hint="Lokal nur, solange dieser PC läuft."),
    Feature("gauges", "Tachos (interner Durchsatz)", LIMITED,
            local_hint="Lokal nur, solange dieser PC läuft."),
    Feature("patterns", "Muster und Heatmap", LIMITED,
            local_hint="Lokal mit Lücken, wenn dieser PC aus ist."),
    Feature("notifications", "Benachrichtigungen", LIMITED,
            local_hint="Lokal nur, solange die App läuft."),
    # Immer lokal
    Feature("local_measurement", "WLAN-Telemetrie und Traceroute dieses PCs", FULL),
    Feature("unifi_detectors", "UniFi-Detektoren", FULL),
    Feature("speed_monitor_bridge", "Brücke zum Speed-Monitor", FULL),
    Feature("settings", "Einstellungen", FULL),
)
BY_ID: dict[str, Feature] = {f.id: f for f in FEATURES}

# Tatsächliche Bindung des laufenden Servers (von run.py gemeldet, sonst None).
_bind_lock = threading.Lock()
_current_bind: Optional[tuple[str, int]] = None
_lan_host: str = "0.0.0.0"


def server_module_enabled() -> bool:
    from nc.settings import store
    try:
        return bool(store.get(SETTING_KEY))
    except Exception:  # noqa: BLE001 - DB noch nicht offen: sicherer Standard
        return False


def stage() -> str:
    return STAGE_SERVER if server_module_enabled() else STAGE_LOCAL


def status(feature_id: str, current_stage: Optional[str] = None) -> str:
    f = BY_ID[feature_id]
    return f.server if (current_stage or stage()) == STAGE_SERVER else f.local


def is_available(feature_id: str) -> bool:
    return status(feature_id) != UNAVAILABLE


def unavailable_error(feature_id: str) -> HTTPException:
    f = BY_ID[feature_id]
    return HTTPException(status_code=409, detail={
        "code": ERROR_CODE, "feature": f.id,
        "message": f"{f.label}: {HINT_REQUIRES}. Einschalten unter Einstellungen → Server-Modul.",
    })


def require(feature_id: str) -> Callable[[], None]:
    """FastAPI-Abhängigkeit: 409 mit code=server_module_required, wenn die Funktion
    in der aktuellen Stufe gesperrt ist."""
    if feature_id not in BY_ID:
        raise KeyError(feature_id)

    def dependency() -> None:
        if not is_available(feature_id):
            raise unavailable_error(feature_id)
    dependency.__name__ = f"require_{feature_id}"
    return dependency


# --- Bindung -----------------------------------------------------------------

def desired_bind_host(lan_host: str = "0.0.0.0") -> str:
    """Adresse, an die der Server binden soll: Stufe 1 nur 127.0.0.1, Stufe 2 die
    LAN-Adresse aus config.yaml (server.host, Standard 0.0.0.0)."""
    if not server_module_enabled():
        return LOOPBACK_BIND
    return lan_host or "0.0.0.0"


def set_current_bind(host: Optional[str], port: Optional[int] = None, lan_host: str = "0.0.0.0") -> None:
    """Von run.py nach dem Binden gemeldet. lan_host = server.host aus config.yaml."""
    global _current_bind, _lan_host
    with _bind_lock:
        _current_bind = (host, int(port or 0)) if host else None
        _lan_host = lan_host or "0.0.0.0"


def current_bind() -> Optional[tuple[str, int]]:
    with _bind_lock:
        return _current_bind


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def restart_required() -> bool:
    """True, wenn die laufende Bindung nicht zur Stufe passt (run.py bindet dann neu)."""
    with _bind_lock:
        cur, lan = _current_bind, _lan_host
    if cur is None:
        return False
    return cur[0] != desired_bind_host(lan)


# --- Gesamtbild für die Oberfläche --------------------------------------------

def snapshot() -> dict:
    from nc.core import auth
    st = stage()
    cur = current_bind()
    features = {}
    for f in FEATURES:
        s = f.server if st == STAGE_SERVER else f.local
        hint = None
        if st == STAGE_LOCAL and s == LIMITED:
            hint = HINT_SERVER
        elif st == STAGE_LOCAL and s == UNAVAILABLE:
            hint = HINT_REQUIRES
        features[f.id] = {"label": f.label, "status": s, "hint": hint,
                          "detail": f.local_hint if st == STAGE_LOCAL and s != FULL else None,
                          "requires_server_module": f.local == UNAVAILABLE}
    return {
        "stage": st,
        "server_module_enabled": st == STAGE_SERVER,
        "bind": {"host": cur[0], "port": cur[1], "lan": not _is_loopback(cur[0])} if cur else None,
        "restart_required": restart_required(),
        "access": {
            "session_required": True,
            "admin_password_relevant": st == STAGE_SERVER,
            "admin_password_set": auth.has_password(),
        },
        "features": features,
    }
