"""Stockwerke und die automatische Zuordnung aus Gerätenamen."""
from __future__ import annotations

import re
from typing import Optional

FLOOR_LABELS = ["Keller", "EG", "1.OG", "2.OG"]

_FLOOR_PATTERNS = [
    # Reihenfolge wichtig: spezifische Muster zuerst ("2.OG" enthält auch "OG").
    ("2.OG", re.compile(r"\b2\.?\s*og\b|\bdg\b|büro|buero", re.IGNORECASE)),
    ("1.OG", re.compile(r"\b1\.?\s*og\b|\bog\b", re.IGNORECASE)),
    ("EG", re.compile(r"\beg\b", re.IGNORECASE)),
    ("Keller", re.compile(r"keller|\bug\b", re.IGNORECASE)),
]


def guess_floor(name: Optional[str]) -> Optional[str]:
    """Errät das Stockwerk aus dem Gerätenamen (z.B. 'Switch 1.OG' -> 1.OG,
    'AP Büro' -> 2.OG). Wird nur genutzt, solange keine manuelle Zuordnung existiert."""
    if not name:
        return None
    for floor, pattern in _FLOOR_PATTERNS:
        if pattern.search(name):
            return floor
    return None
