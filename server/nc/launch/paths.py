"""Datenordner je Startart (P16).

- **Dienst:** ``%ProgramData%\\NightmareCatcher`` (unabhängig von der Anmeldung, nur
  SYSTEM, Administratoren, das Dienstkonto und der einrichtende Nutzer haben Zugriff).
- **Desktop:** wie bisher der Ordner der EXE (aus dem Quellcode: das aktuelle
  Verzeichnis). Früher galt immer das aktuelle Verzeichnis; beim Autostart über den
  Run-Key ist das aber oft ``C:\\Windows\\System32``. Der EXE-Ordner ist beim
  Doppelklick derselbe Ordner, Bestandsdaten bleiben also, wo sie sind.
- ``NC_DATA_DIR`` übersteuert beides (Tests, portable Installation).

In diesem Ordner liegen config.yaml, netdiag.db, die Logdatei und die
Laufzeitdateien aus uikey.py.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping, Optional

APP_DIR_NAME = "NightmareCatcher"
SERVICE_NAME = "NightmareCatcher"
DB_NAME = "netdiag.db"
CONFIG_NAME = "config.yaml"
LOG_NAME = "nightmarecatcher-server.log"
EXE_NAME = "NightmareCatcher-Server.exe"

MODE_DESKTOP = "desktop"
MODE_SERVICE = "service"


def program_data_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("ProgramData") or env.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(base) / APP_DIR_NAME


def program_files_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("ProgramFiles") or env.get("PROGRAMFILES") or r"C:\Program Files"
    return Path(base) / APP_DIR_NAME


def user_log_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """Vom Nutzer beschreibbarer Ordner für das Log des Tray-Clients."""
    env = os.environ if env is None else env
    base = env.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / APP_DIR_NAME


def exe_dir() -> Optional[Path]:
    """Ordner der laufenden EXE (nur im PyInstaller-Build), sonst None."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return None


def data_dir(mode: str, env: Optional[Mapping[str, str]] = None, cwd: Optional[Path] = None) -> Path:
    env = os.environ if env is None else env
    override = (env.get("NC_DATA_DIR") or "").strip()
    if override:
        # relativ zum Startordner auflösen: Die EXE wechselt danach in den Datenordner (chdir)
        p = Path(override).expanduser()
        return p if p.is_absolute() else (Path(cwd or os.getcwd()) / p).resolve()
    if mode == MODE_SERVICE:
        return program_data_dir(env)
    return exe_dir() or Path(cwd or os.getcwd())


def resolve_db_path(configured: str, base: Path) -> Path:
    """database.path aus config.yaml relativ zum Datenordner auflösen."""
    p = Path(configured or DB_NAME)
    return p if p.is_absolute() else base / p
