"""Zeiträume wie beim Speed-Monitor: 5m, 1h, 24h, 7d, 30d."""
from __future__ import annotations

import time
from typing import Literal, Optional

from fastapi import HTTPException

Range = Literal["5m", "1h", "24h", "7d", "30d"]
RANGES: dict[str, int] = {"5m": 300, "1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
DEFAULT_RANGE = "24h"


def seconds(range_: Optional[str]) -> int:
    key = range_ or DEFAULT_RANGE
    if key not in RANGES:
        raise HTTPException(status_code=422, detail=f"Unbekannter Zeitraum '{key}' (erlaubt: {', '.join(RANGES)})")
    return RANGES[key]


def since(range_: Optional[str], now: Optional[float] = None) -> float:
    return (now or time.time()) - seconds(range_)
