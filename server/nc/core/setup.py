"""Einrichtungsassistent: Zustand „erster Start erledigt?“ (Konzept 2.1, P15).

Der Assistent erscheint beim ersten Öffnen der Oberfläche, bis er abgeschlossen oder
übersprungen wurde. Der Zustand liegt in der DB außerhalb des Einstellungs-Schemas
(Schlüssel ``ui_setup``), wandert also weder in den Export noch in den Import: Er
gehört zu diesem Gerät.

Bestands-Installationen sollen den Assistenten nach dem Update nicht sehen. Ohne
gespeicherten Zustand gilt die Einrichtung daher als erledigt, wenn das Server-Modul
an ist (Bestands-DBs werden von P11 auf „an“ gesetzt) oder UniFi schon eingetragen ist.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from nc.db import repo_settings

SETTING_KEY = "ui_setup"
CHOICES = ("local", "server", "skipped")


def _implicitly_done() -> bool:
    from nc.settings import store
    try:
        return bool(store.get("server_module_enabled")) or bool(
            (store.get("unifi_controller_url") or "").strip())
    except Exception:  # noqa: BLE001 - DB nicht offen
        return False


def state() -> dict[str, Any]:
    """{"completed": bool, "choice": "local"|"server"|"skipped"|None, "ts": float|None}"""
    try:
        stored: Optional[dict] = repo_settings.get(SETTING_KEY)
    except Exception:  # noqa: BLE001
        stored = None
    if isinstance(stored, dict) and "completed" in stored:
        return {"completed": bool(stored["completed"]), "choice": stored.get("choice"),
                "ts": stored.get("ts")}
    return {"completed": _implicitly_done(), "choice": None, "ts": None}


def set_state(completed: bool, choice: Optional[str] = None) -> dict[str, Any]:
    if choice is not None and choice not in CHOICES:
        raise ValueError(f"choice muss eines von {', '.join(CHOICES)} sein")
    repo_settings.set(SETTING_KEY, {"completed": bool(completed), "choice": choice, "ts": time.time()})
    return state()
