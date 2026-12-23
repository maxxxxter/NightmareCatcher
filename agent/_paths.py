"""Macht das gemeinsame Paket ``ncommon`` (common/ncommon) importierbar.

Aus dem Quellcode gestartet liegt common/ neben agent/ und wird hier in den
Suchpfad gehängt. In der EXE bündelt PyInstaller ncommon direkt mit
(``--paths ..\\common --collect-submodules ncommon``), dann ist nichts zu tun.
Jedes Startmodul des Agenten importiert diese Datei als Erstes.
"""
from __future__ import annotations

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    _common = Path(__file__).resolve().parent.parent / "common"
    if _common.is_dir() and str(_common) not in sys.path:
        sys.path.insert(0, str(_common))
