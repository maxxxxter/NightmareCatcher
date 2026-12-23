"""Controller-Log und Alarme nach Fehlerquellen durchsuchen (F6, nur alte API)."""
from __future__ import annotations

from nc.core.events import emit

# Schlüsselwörter, nach denen die Controller-Logs durchsucht werden.
LOG_KEYWORDS = (
    "disconnect", "lost contact", "restart", "reboot", "radar", "dfs",
    "channel", "wan", "offline", "upgrade", "stp", "loop", "blocked",
    "poweroff", "isolated",
)
WIFI_LOG_HINTS = ("radar", "dfs", "channel", "wireless", "wlan", "roam")

_seen_log_ids: set[str] = set()


def reset() -> None:
    global _seen_log_ids
    _seen_log_ids = set()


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
