"""Zeichensatz der Ausgaben von Windows-Konsolenprogrammen.

ping, tracert und netsh schreiben in der OEM-Codepage (auf deutschem Windows
cp850), nicht in der ANSI-Codepage (cp1252), die Python bei ``text=True``
annimmt. Falsch dekodiert wird aus „Übertragungsrate“ z. B. „šbertragungsrate“.
"""
from __future__ import annotations

import platform
from functools import lru_cache

FALLBACK_OEM = "cp850"


@lru_cache(maxsize=1)
def console_encoding() -> str:
    """Codec für die Ausgabe von Konsolenprogrammen.

    Windows: OEM-Codepage über ``GetOEMCP()`` (Rückfall cp850), sonst UTF-8.
    """
    if platform.system().lower() != "windows":
        return "utf-8"
    try:
        import codecs
        import ctypes

        cp = int(ctypes.windll.kernel32.GetOEMCP())  # type: ignore[attr-defined]
        name = f"cp{cp}"
        codecs.lookup(name)
        return name
    except Exception:
        return FALLBACK_OEM
