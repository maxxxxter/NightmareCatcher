"""Wie der Kern gerade läuft (P16): Startart, Datenordner, Übergabe an den Dienst.

Wird vom Startadapter (nc.launch) einmal gesetzt und von der API gelesen
(api/service.py, Autostart in api/admin.py). In Tests bleibt die Startart
"desktop" ohne Datenordner.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional

MODE_DESKTOP = "desktop"
MODE_SERVICE = "service"

_lock = threading.Lock()
_state: dict = {"mode": MODE_DESKTOP, "data_dir": None, "ui_key_hash": None, "install_handler": None}


def configure(mode: str, data_dir: Optional[Path], ui_key_hash: Optional[str] = None) -> None:
    with _lock:
        _state.update(mode=mode, data_dir=Path(data_dir) if data_dir else None, ui_key_hash=ui_key_hash)


def mode() -> str:
    return _state["mode"]


def is_service() -> bool:
    return _state["mode"] == MODE_SERVICE


def data_dir() -> Optional[Path]:
    return _state["data_dir"]


def ui_key_hash() -> Optional[str]:
    return _state["ui_key_hash"]


def set_install_handler(handler: Optional[Callable[[], None]]) -> None:
    """Der Desktop-Adapter meldet hier, wie er sich an den Dienst übergibt
    (Kern stoppen, Einrichtung mit UAC starten, Tray-Client werden)."""
    with _lock:
        _state["install_handler"] = handler


def install_handler() -> Optional[Callable[[], None]]:
    return _state["install_handler"]


def reset() -> None:
    configure(MODE_DESKTOP, None, None)
    set_install_handler(None)
