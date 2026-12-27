"""Rolle dieser Instanz beim Rollenwechsel (Konzept 2.1, Paket P14).

Zwei Rollen:

- ``standalone`` (ab Werk): diese Instanz wertet selbst aus. Ob nur für diesen PC
  (Stufe 1) oder als Heimnetz-Server (Stufe 2) entscheidet ``core.capabilities``.
- ``agent``: ein **anderer** PC ist Heimnetz-Server geworden, dieser PC meldet dort
  als Agent. Die eigene Auswertung ruht (keine UniFi-Abfrage, keine Messung in
  die eigene Datenbank (die Messung meldet an den Server), keine Diagnose, keine Benachrichtigungen), damit nichts
  doppelt läuft. Die bisherige Historie wird einmalig zum Server hochgeladen
  (``nc.migration``) und bleibt zusätzlich hier liegen (kein Löschen).

Regel 1 (ein UniFi-Abfrager unter den NightmareCatcher-Instanzen):
:func:`unifi_poller_allowed` ist nur ``True``, solange diese Instanz nicht
Agent eines anderen Servers ist. Die Prüfung sitzt zentral in der
Loop-Aufsicht (``core.registry``, :func:`loop_allowed`), nicht in den Paketen.

Das Server-Modul hat Vorrang: Ist ``server_module_enabled`` an, gilt die Rolle
``standalone`` (der Wechsel zum Agenten wird vorher abgelehnt, siehe
:func:`switch_to_agent`).

Python-Schnittstelle (z. B. für die Kopplung P13 und die Oberfläche P15):
    role.current()                       -> "standalone" | "agent"
    role.is_agent()                      -> bool
    role.upstream()                      -> {"url", "agent_token"} | None
    role.switch_to_agent(url, token, name=None)  -> Zustand; startet das Hochladen
    role.switch_to_standalone()          -> Zustand; eigene Auswertung läuft wieder
    role.unifi_poller_allowed()          -> bool  (Regel 1)
    role.loop_allowed(loop_name)         -> bool  (Aufsicht der Hintergrund-Loops)
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any, Optional
from urllib.parse import urlsplit

ROLE_STANDALONE = "standalone"
ROLE_AGENT = "agent"

# Diese Loops laufen auch als Agent weiter: Aufräumen, Update-Hinweis, das
# Hochladen selbst und die Messung an diesem PC (meldet dann per HTTP an den Server,
# siehe collectors.local_measure). Alle anderen ruhen (UniFi, Dauerping, Diagnose,
# Benachrichtigungen, Brücke), weil der Server sie übernimmt.
AGENT_LOOPS = frozenset({"prune", "update_check", "history_upload", "local_measure"})



class RoleError(ValueError):
    """Wechsel nicht möglich (Text für die Oberfläche)."""


# --- Speicher -----------------------------------------------------------------

def _load() -> dict:
    """Zustand aus ``role_state``. Ohne Zwischenspeicher: die Tabelle ist winzig, und
    so sieht jede Stelle sofort den aktuellen Stand (auch nach Wechsel der Datenbank)."""
    from nc.db.conn import query
    try:
        rows = query("SELECT key, value FROM role_state")
    except Exception:  # noqa: BLE001 - DB noch nicht offen oder Tabelle fehlt: sicherer Standard
        return {}
    data: dict[str, Any] = {}
    for r in rows:
        try:
            data[r["key"]] = json.loads(r["value"])
        except ValueError:
            continue
    return data


def _save(changes: dict) -> None:
    from nc.db.conn import tx
    with tx() as c:
        for k, v in changes.items():
            if v is None:
                c.execute("DELETE FROM role_state WHERE key = ?", (k,))
            else:
                c.execute("INSERT INTO role_state (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (k, json.dumps(v)))


def get(key: str, default: Any = None) -> Any:
    return _load().get(key, default)


def set_values(**changes: Any) -> None:
    """Zustand ändern (``None`` löscht den Schlüssel). Für nc.migration."""
    _save(changes)


# --- Abfragen -----------------------------------------------------------------

def _server_module_on() -> bool:
    from nc.core import capabilities
    return capabilities.server_module_enabled()


def current() -> str:
    if _load().get("role") == ROLE_AGENT and not _server_module_on():
        return ROLE_AGENT
    return ROLE_STANDALONE


def is_agent() -> bool:
    return current() == ROLE_AGENT


def upstream() -> Optional[dict]:
    """Server, an den dieser PC als Agent meldet (nur in der Rolle ``agent``)."""
    d = _load()
    if not is_agent() or not d.get("upstream_url"):
        return None
    return {"url": d["upstream_url"], "agent_token": d.get("upstream_token") or ""}


def unifi_poller_allowed() -> bool:
    """Regel 1: Nur eine NightmareCatcher-Instanz fragt UniFi ab. Als Agent eines
    anderen Servers fragt diese Instanz UniFi nicht ab."""
    return not is_agent()


def loop_allowed(loop_name: str) -> bool:
    if loop_name in AGENT_LOOPS:
        return True
    return not is_agent()


# --- Wechsel ------------------------------------------------------------------

def normalize_url(url: str) -> str:
    """``192.168.1.10:8000`` -> ``http://192.168.1.10:8000``; prüft Schema und Host."""
    url = (url or "").strip()
    if not url:
        raise RoleError("Bitte die Adresse des Heimnetz-Servers angeben.")
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RoleError("Die Server-Adresse muss wie http://192.168.1.10:8000 aussehen.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise RoleError("Die Server-Adresse darf keine Zugangsdaten, Parameter oder Anker enthalten.")
    if parts.path not in ("", "/"):
        raise RoleError("Bitte nur Adresse und Port angeben, ohne Pfad.")
    try:
        parts.port  # noqa: B018 - wirft bei ungültigem Port
    except ValueError as e:
        raise RoleError("Ungültiger Port in der Server-Adresse.") from e
    return f"{parts.scheme}://{parts.netloc}"


def ensure_can_switch() -> None:
    """Wirft RoleError, wenn dieser PC gerade nicht Agent werden darf (Server-Modul an).
    Für die Kopplung per Code: vorher prüfen, damit kein Code umsonst eingelöst wird."""
    if _server_module_on():
        raise RoleError("Dieser PC ist selbst Heimnetz-Server. Bitte zuerst unter Einstellungen → "
                        "Server-Modul den Schalter ausschalten.")


def switch_to_agent(url: str, agent_token: str = "", server_name: Optional[str] = None) -> dict:
    """Dieser PC wird Agent des Servers unter ``url``. Die eigene Auswertung ruht ab
    sofort (Loop-Aufsicht), das Hochladen der Historie startet im Hintergrund.

    Abgelehnt, solange hier das Server-Modul an ist (ein Server kann nicht zugleich
    Agent eines anderen sein)."""
    if _server_module_on():
        raise RoleError("Dieser PC ist selbst Heimnetz-Server. Bitte zuerst unter Einstellungen → "
                        "Server-Modul den Schalter ausschalten.")
    url = normalize_url(url)
    token = (agent_token or "").strip()
    if len(token) > 200:
        raise RoleError("Das Agent-Token ist zu lang.")
    prev = _load()
    same_server = prev.get("upstream_url") == url
    changes: dict[str, Any] = {
        "role": ROLE_AGENT,
        "upstream_url": url,
        "upstream_token": token,
        "upstream_name": (server_name or "").strip()[:80] or None,
        "switched_ts": time.time(),
    }
    was_agent = prev.get("role") == ROLE_AGENT
    if not (same_server and was_agent and prev.get("upload_state") == "done"):
        # Neuer Server oder Rückkehr aus der eigenen Auswertung: Hochladen läuft neu an
        # (der Server meldet, was er schon hat; neue Historie seit dem letzten Mal kommt dazu).
        # Nur ein wiederholter Aufruf in derselben Agent-Sitzung lässt "fertig" stehen.
        changes.update({"upload_state": "pending", "upload_error": None, "upload_finished_ts": None,
                        "upload_progress": None, "upload_attempts": 0,
                        # Stand wird beim ersten Versuch festgehalten, wenn die Erzeuger ruhen.
                        "upload_upto": None})
    same_token = (prev.get("upstream_token") or "") == token
    if not (same_server and same_token and was_agent):
        # Neue Upload-Sitzung (anderes Ziel oder anderes Token): ein noch laufender Versuch
        # mit den alten Zugangsdaten bricht ab und schreibt seinen Zustand nicht mehr
        # (nc.migration.uploader.attempt), z. B. kein "failed" aus einer 401 des alten Tokens.
        changes["upload_session"] = uuid.uuid4().hex
    _save(changes)
    from nc.core.events import emit
    emit("server", "info", "system",
         f"Dieser PC meldet jetzt als Agent an {url}. Die eigene Auswertung ruht, die Historie wird hochgeladen.",
         detail={"upstream_url": url, "local_role_change": True})
    wake_uploader()
    return state()


def switch_to_standalone() -> dict:
    """Zurück zur eigenen Auswertung. Hochgeladene Daten bleiben auf beiden Seiten."""
    if _load().get("role") != ROLE_AGENT:
        return state()
    _save({"role": ROLE_STANDALONE, "switched_ts": time.time(), "upload_session": uuid.uuid4().hex})
    from nc.core.events import emit
    emit("server", "info", "system", "Dieser PC wertet wieder selbst aus (nicht mehr Agent eines Servers).",
         detail={"local_role_change": True})
    return state()


def retry_upload() -> dict:
    if not is_agent():
        raise RoleError("Hochladen gibt es nur, wenn dieser PC Agent eines anderen Servers ist.")
    _save({"upload_state": "pending", "upload_error": None})
    wake_uploader()
    return state()


# Weckt den Upload-Loop (gesetzt von nc.collectors.history_upload).
_uploader_wake = threading.Event()


def wake_uploader() -> None:
    _uploader_wake.set()


def uploader_event() -> threading.Event:
    return _uploader_wake


def state() -> dict:
    """Zustand für GET /api/v2/role (ohne Token)."""
    from nc.core import capabilities
    d = _load()
    role = current()
    up = None
    if d.get("upstream_url"):
        up = {"url": d["upstream_url"], "name": d.get("upstream_name"),
              "token_set": bool(d.get("upstream_token"))}
    return {
        "role": role,
        "stage": capabilities.stage(),
        "server_module_enabled": capabilities.server_module_enabled(),
        "unifi_poller": unifi_poller_allowed(),
        "upstream": up if role == ROLE_AGENT else None,
        "last_upstream": up if role != ROLE_AGENT else None,
        "switched_ts": d.get("switched_ts"),
        "upload": {
            "state": d.get("upload_state") or ("none" if role != ROLE_AGENT else "pending"),
            "error": d.get("upload_error"),
            "attempts": d.get("upload_attempts") or 0,
            "finished_ts": d.get("upload_finished_ts"),
            "progress": d.get("upload_progress") or {},
        },
        "paused_loops": sorted(_paused_loop_names()) if role == ROLE_AGENT else [],
    }


def producers_quiet() -> bool:
    """Laufen keine ruhenden Loops mehr (auch ihr Aufräumen ist fertig)? Erst dann hält
    das Hochladen den Stand fest."""
    from nc.core.registry import REGISTRY
    if any(i.running for n, i in REGISTRY.loops.items() if n not in AGENT_LOOPS):
        return False
    # Die Messung läuft als Agent weiter, schreibt aber erst nach dem Wechsel ihres
    # Messkerns (nächster Durchlauf) nicht mehr in die eigene Datenbank.
    try:
        from nc.collectors import local_measure
    except ImportError:  # pragma: no cover
        return True
    return not isinstance(local_measure.current(), local_measure.LocalMeasureCore)


def _paused_loop_names() -> set[str]:
    from nc.core.registry import REGISTRY
    return {n for n in REGISTRY.loops if n not in AGENT_LOOPS}


def reset() -> None:
    """Nur für Tests."""
    _uploader_wake.clear()
