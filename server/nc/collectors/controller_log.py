"""Controller-Log und Alarme nach Fehlerquellen durchsuchen (F6, nur alte API)."""
from __future__ import annotations

import logging
import time
from typing import Optional

from nc.core.events import emit
from nc.db.conn import query_one

log = logging.getLogger("nc.collectors.controller_log")

# Schlüsselwörter, nach denen die Controller-Logs durchsucht werden.
LOG_KEYWORDS = (
    "disconnect", "lost contact", "restart", "reboot", "radar", "dfs",
    "channel", "wan", "offline", "upgrade", "stp", "loop", "blocked",
    "poweroff", "isolated",
)
WIFI_LOG_HINTS = ("radar", "dfs", "channel", "wireless", "wlan", "roam")

_seen_log_ids: set[str] = set()
# Untergrenze für Eintragszeiten (Sekunden): letztes gespeichertes
# Controller-Ereignis aus der DB bzw. Startzeit. None = noch nicht ermittelt.
_watermark: Optional[float] = None
_started_at: float = time.time()

_CATEGORIES = ("controller_log", "controller_alarm")


def reset() -> None:
    global _seen_log_ids, _watermark, _started_at
    _seen_log_ids = set()
    _watermark = None
    _started_at = time.time()


def _load_watermark() -> float:
    """Zeit des letzten gespeicherten Controller-Ereignisses, bei leerer DB der Start.
    Damit landen nach einem Server-Neustart die letzten 100 Logs und alle offenen
    Alarme nicht erneut in der DB."""
    try:
        row = query_one("SELECT MAX(ts) AS ts FROM events WHERE category IN (?, ?)", _CATEGORIES)
        if row is not None and row["ts"] is not None:
            return float(row["ts"])
    except Exception:  # noqa: BLE001 - ohne DB: wie leere DB
        log.debug("Controller-Log: letzter Stand nicht lesbar", exc_info=True)
    return _started_at


def _alarm_known(eid: str) -> bool:
    try:
        return query_one(
            "SELECT 1 FROM events WHERE category = 'controller_alarm' "
            "AND json_extract(detail_json, '$.id') = ? LIMIT 1", (str(eid),)) is not None
    except Exception:  # noqa: BLE001 - z. B. kaputtes JSON: lieber melden als verschlucken
        log.debug("Controller-Alarm %s: Prüfung gegen DB fehlgeschlagen", eid, exc_info=True)
        return False


def _entry_ts(entry: dict) -> Optional[float]:
    t = entry.get("time")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return t / 1000 if t > 1e12 else float(t) if t > 1e9 else None
    return None


def scan_controller_logs(ctrl_events: list[dict], alarms: list[dict], now: float, include_wifi: bool = True) -> None:
    """Controller-Log und Alarme nach Fehlerquellen durchsuchen.

    Dedupliziert per Log-ID (im Speicher), über die Zeit des letzten
    gespeicherten Controller-Ereignisses (übersteht Server-Neustarts) und bei
    Alarmen zusätzlich über ihre ID in der DB."""
    global _seen_log_ids, _watermark
    if _watermark is None:
        _watermark = _load_watermark()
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
        entry_ts = _entry_ts(entry)
        if entry_ts is not None and entry_ts <= _watermark:
            continue  # schon vor dem letzten Stand bekannt
        if category == "controller_alarm" and _alarm_known(eid):
            continue
        text = f"{entry.get('key', '')} {entry.get('msg', '')}".lower()
        if category == "controller_log" and not any(kw in text for kw in LOG_KEYWORDS):
            continue
        if not include_wifi and (entry.get("ap_name") or entry.get("ap") or any(h in text for h in WIFI_LOG_HINTS)):
            continue
        device = (entry.get("sw_name") or entry.get("ap_name") or entry.get("gw_name")
                  or entry.get("hostname") or "UniFi")
        ts = entry_ts if entry_ts is not None else now
        msg = entry.get("msg") or entry.get("key") or "Unbekannter Log-Eintrag"
        emit("unifi", severity, category, f"UniFi-Log: {msg}", device_name=device,
             detail={"key": entry.get("key"), "id": eid}, ts=ts)
