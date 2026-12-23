"""Regeln, ob und wann benachrichtigt wird: Mindest-Schwere, Ruhezeiten, Schalter."""
from __future__ import annotations

import time

from ncommon.categories import CATEGORY_TOGGLE, SEVERITIES

# Kategorien, die nie eine Benachrichtigung auslösen (Marker setzt der Nutzer selbst,
# notify_failed würde sonst eine Schleife bilden).
NEVER_NOTIFY = {"user_marker", "notify_failed"}

SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}  # info 0, warning 1, critical 2


def rank(severity: str | None) -> int:
    return SEVERITY_RANK.get(severity or "warning", 1)


def worst(severities) -> str:
    best = "info"
    for s in severities:
        if rank(s) > rank(best):
            best = s
    return best


def parse_hhmm(value: str) -> int | None:
    """'22:30' -> Minuten seit Mitternacht; ungültig/leer -> None."""
    try:
        h, m = str(value or "").strip().split(":")
        h, m = int(h), int(m)
    except (ValueError, AttributeError):
        return None
    if 0 <= h <= 23 and 0 <= m <= 59:
        return h * 60 + m
    return None


def in_quiet_hours(s: dict, now: float | None = None) -> bool:
    """Liegt der Zeitpunkt (Ortszeit des Servers) in der Ruhezeit? Über Mitternacht erlaubt."""
    start = parse_hhmm(s.get("notify_quiet_hours_start", ""))
    end = parse_hhmm(s.get("notify_quiet_hours_end", ""))
    if start is None or end is None or start == end:
        return False
    lt = time.localtime(now if now is not None else time.time())
    minute = lt.tm_hour * 60 + lt.tm_min
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def event_qualifies(event: dict, s: dict) -> bool:
    """Soll dieses Ereignis eine Benachrichtigung auslösen?"""
    category = event.get("category")
    if category in NEVER_NOTIFY:
        return False
    toggle = CATEGORY_TOGGLE.get(category)
    if toggle and s.get(toggle) is False:
        return False
    return rank(event.get("severity")) >= rank(s.get("notify_min_severity", "critical"))
