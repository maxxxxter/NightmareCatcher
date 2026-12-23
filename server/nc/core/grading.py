"""Bewertung von Messwerten: ok / warning / critical / unknown."""
from __future__ import annotations

from typing import Iterable, Optional

LEVELS = ("ok", "warning", "critical", "unknown")
LEVEL_ORDER = {"unknown": -1, "ok": 0, "warning": 1, "critical": 2}


def grade(value: Optional[float], warn: float, crit: float, higher_is_bad: bool = True) -> str:
    if value is None:
        return "unknown"
    if higher_is_bad:
        if value >= crit:
            return "critical"
        if value >= warn:
            return "warning"
    else:
        if value <= crit:
            return "critical"
        if value <= warn:
            return "warning"
    return "ok"


def worst(levels: Iterable[str], default: str = "ok") -> str:
    """Schlechtester Zustand; 'unknown' zählt nur, wenn sonst nichts da ist."""
    result = None
    for lvl in levels:
        if result is None or LEVEL_ORDER.get(lvl, -1) > LEVEL_ORDER.get(result, -1):
            result = lvl
    return result if result is not None else default
