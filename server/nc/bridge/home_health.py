"""F10: Ampel „Heimnetz“ für den Speed-Monitor (GET /api/v2/home-health).

Bewusst **nur drinnen**: Was die Leitung nach draußen betrifft (Bereich
``internet``, Meldungen des Speed-Monitors, der Internet-Dauerping mit den
Kategorien ``internet_ping_timeout``/``internet_ping_latency``), zählt hier
nicht. Sonst würde der Speed-Monitor seine eigene WAN-Störung als
„Heimnetz rot“ zurückbekommen.

Quellen:
- offene Störungsfälle (P3, Tabelle incidents); Stufe genau wie in der Übersicht
  (``engine.incident_level``: kritisch mit Sicherheit unter 0,6 -> warning); Fälle
  draußen (``scope.area`` internet/outside bzw. ``scope.outside``) zählen nicht,
- Ereignisse der letzten 15 min (warning/critical, Überwachungs-Schalter
  beachtet) ohne: Agent-Verlust/Jitter zu Internet-Zielen, Diagnose-Meldungen
  zu Fällen (zählen über den Fall), ``notify_failed``,
- Gateway-Auslastung (CPU, Speicher, Temperatur),
- UniFi-Geräte offline.
"""
from __future__ import annotations

import time
from typing import Optional

from ncommon.categories import CATEGORIES, CATEGORY_TOGGLE
from ncommon.version import APP_VERSION

from nc.core import state
from nc.db import repo_events, repo_incidents, repo_unifi
from nc.diagnosis import engine
from nc.diagnosis.snapshot import target_kind
from nc.settings import store as settings

EVENT_WINDOW_S = 900
DEVICE_FRESH_S = 300
MAX_REASONS = 6
MAX_INCIDENTS = 5
MAX_EVENTS = 5000
_ORDER = {"unknown": -1, "ok": 0, "warning": 1, "critical": 2}


#: Kategorien des Internet-Dauerpings vor 2.0 (damals ohne eigene Kategorie).
_LEGACY_PING_CATEGORIES = ("ping_timeout", "ping_latency")


def _is_legacy_internet_ping(e: dict) -> bool:
    """Altes Ereignis des Internet-Dauerpings (vor den Kategorien ``internet_ping_*``).

    Entscheidung: Solche Ereignisse zählen weiter als „draußen“ und werden ignoriert.
    Sie können nur noch in den ersten 15 min nach dem Update im Fenster liegen
    (``EVENT_WINDOW_S``); ohne diese Ausnahme würde der Speed-Monitor kurz nach dem
    Update seine eigene WAN-Störung als „Heimnetz rot“ zurückbekommen. Neue Ereignisse
    des Internet-Ziels tragen immer ``internet_ping_*``; Gateway und Wächter heißen nie
    „Internet“, der Text-Vergleich trifft also nur Altbestand.
    """
    return (e.get("category") in _LEGACY_PING_CATEGORIES and e.get("source") == "server"
            and " zu Internet (" in (e.get("message") or ""))


#: Ereignisse, die nichts über das Heimnetz sagen (Benachrichtigung fehlgeschlagen u. ä.).
_IGNORED_CATEGORIES = {"notify_failed", "user_marker"}


def _is_agent_internet_event(e: dict, s: dict) -> bool:
    """Agent-Meldung (Verlust/Jitter) zu einem Internet-Ziel: Bei einer WAN-Störung melden alle
    Agenten Verlust zu 1.1.1.1 & Co. – das ist draußen, nicht im Heimnetz."""
    if e.get("source") != "agent":
        return False
    d = e.get("detail") or {}
    label, ip = d.get("target_label"), d.get("target_ip")
    if not (label or ip):
        return False
    if str(label or "").strip().lower().startswith("internet"):
        return True
    return target_kind(str(label or ""), ip, s) == "internet"


def _is_outside_event(e: dict, s: Optional[dict] = None) -> bool:
    if e.get("source") == "bridge":
        return True
    cat = CATEGORIES.get(e.get("category") or "", {})
    if cat.get("area") == "internet":       # u. a. internet_ping_timeout/_latency, wan_*, bridge_alert
        return True
    if s is not None and _is_agent_internet_event(e, s):
        return True
    return _is_legacy_internet_ping(e)


def compute(now: Optional[float] = None) -> dict:
    now = now or time.time()
    s = settings.get_all(mask_secrets=False)
    worst = "ok"
    reasons: list[str] = []

    def bump(level: str, reason: str) -> None:
        nonlocal worst
        if level not in ("warning", "critical"):
            return
        if reason not in reasons:
            reasons.append(reason)
        if _ORDER[level] > _ORDER[worst]:
            worst = level

    incidents = []
    open_incidents = repo_incidents.list_open()
    levels = engine.open_incident_levels(open_incidents)
    for inc in open_incidents:
        lvl = None if engine.is_outside_incident(inc) else levels[inc["id"]]
        if lvl is None:
            continue
        incidents.append({"id": inc["id"], "title": inc["title"], "opened_ts": inc["opened_ts"]})
        bump(lvl, inc["title"])

    events = repo_events.search(now - EVENT_WINDOW_S, limit=MAX_EVENTS, live_only=True)    # neueste zuerst, mit detail
    for e in events:
        if e["category"] in _IGNORED_CATEGORIES or _is_outside_event(e, s):
            continue
        if e["category"] == "diagnosis" and (e.get("detail") or {}).get("incident_id"):
            # Diagnose-Meldungen gehören zu einem Fall; der zählt oben mit seiner Stufe (offen, drinnen)
            # bzw. gar nicht (draußen oder geschlossen). Sonst würde z. B. „Störung erkannt“ eines
            # WAN-Falls das Heimnetz rot färben.
            continue
        toggle = CATEGORY_TOGGLE.get(e["category"])
        if toggle and not s.get(toggle, True):
            continue
        bump(e["severity"], (e["message"] or "")[:90])

    gw = state.gateway_health or {}
    if s.get("monitor_gateway", True):
        levels = gw.get("levels", {}) or {}
        for key, label in (("cpu", "Router-CPU"), ("mem", "Router-Speicher"), ("temp", "Router-Temperatur")):
            bump(levels.get(key, "ok"), f"{label} erhöht")

    devices = repo_unifi.latest_devices()
    if s.get("monitor_ports", True):
        for d in devices:
            if d["state"] is not None and d["state"] != 1 and now - d["ts"] < DEVICE_FRESH_S:
                bump("critical", f"UniFi-Gerät offline: {d['device_name']}")

    has_data = bool(incidents or events or gw or devices
                    or any(bool(b) for b in state.ping_samples.values()))
    level = worst if (has_data or worst != "ok") else "unknown"
    if level == "ok":
        text = "Heimnetz in Ordnung"
    elif level == "unknown":
        text = "Noch keine Daten aus dem Heimnetz"
    else:
        text = incidents[0]["title"] if incidents else reasons[0]
    return {
        "level": level, "label": "Heimnetz", "text": text, "reasons": reasons[:MAX_REASONS],
        "open_incidents": len(incidents), "incidents": incidents[:MAX_INCIDENTS],
        "ts": now, "version": APP_VERSION,
    }
