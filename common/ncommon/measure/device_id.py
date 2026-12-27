"""Feste Geräte-ID eines PCs (Schutz vor Doppelmeldungen).

Misst der NightmareCatcher-Server auf einem PC selbst (Stufe 1 und 2) und läuft
dort zusätzlich ein separater Agent, melden beide denselben PC. Beide Prozesse
leiten dieselbe ID aus einer maschinenweiten Kennung ab, ohne dass sie eine
Datei teilen müssen (der Server läuft später evtl. als Windows-Dienst unter
einem anderen Konto als der Agent im Tray):

- Windows: ``HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid`` (für alle
  Konten lesbar, bleibt bei Updates gleich),
- Linux: ``/etc/machine-id`` bzw. ``/var/lib/dbus/machine-id``,
- macOS: ``IOPlatformUUID`` aus ``ioreg``.

Die Kennung selbst verlässt den PC nicht: gemeldet wird nur ein SHA-256-Hash
mit App-Präfix (``nc1-`` + 24 Hex-Zeichen). Gibt es keine Kennung (selten,
z. B. Container), wird einmalig eine Zufalls-ID in ``fallback_path`` abgelegt.

Die Umgebungsvariable ``NC_DEVICE_ID`` ersetzt die Kennung (geklonte VMs mit
gleicher MachineGuid, mehrere Test-Agenten auf einem PC). Ein gültiger Wert
(``nc1-…``) gilt unverändert, jeder andere wird ebenso gehasht.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import subprocess
import uuid
from pathlib import Path
from typing import Optional

PREFIX = "nc1-"
ID_RE = re.compile(r"^nc1-[0-9a-f]{24}$")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cached: Optional[str] = None


def _windows_machine_guid() -> Optional[str]:
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return None
    for flags in (getattr(winreg, "KEY_WOW64_64KEY", 0), 0):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | flags) as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
                if value:
                    return str(value)
        except OSError:
            continue
    return None


def _linux_machine_id() -> Optional[str]:
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            value = Path(p).read_text(encoding="ascii").strip()
        except OSError:
            continue
        if value:
            return value
    return None


def _mac_platform_uuid() -> Optional[str]:
    try:
        out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                             text=True, timeout=5, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out or "")
    return m.group(1) if m else None


def machine_key() -> Optional[str]:
    """Rohe maschinenweite Kennung oder None (wird nie gemeldet, nur gehasht)."""
    system = platform.system()
    if system == "Windows":
        return _windows_machine_guid()
    if system == "Darwin":
        return _mac_platform_uuid()
    return _linux_machine_id()


def from_key(key: str) -> str:
    """Leitet die Geräte-ID aus einer Kennung ab (gleiche Kennung = gleiche ID)."""
    digest = hashlib.sha256(f"nightmarecatcher-device:{key.strip().lower()}".encode()).hexdigest()
    return PREFIX + digest[:24]


def _fallback(path: Path) -> str:
    try:
        value = path.read_text(encoding="ascii").strip()
        if ID_RE.match(value):
            return value
    except OSError:
        pass
    value = from_key(uuid.uuid4().hex)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="ascii")
    except OSError:
        pass  # ohne Schreibrecht gilt die ID nur bis zum Neustart
    return value


def default_fallback_path() -> Path:
    base = os.environ.get("PROGRAMDATA") if platform.system() == "Windows" else None
    if base:
        return Path(base) / "NightmareCatcher" / "device-id"
    return Path.home() / ".nightmarecatcher" / "device-id"


def device_id(fallback_path: Optional[Path] = None) -> str:
    """Feste Geräte-ID dieses PCs (``nc1-`` + 24 Hex-Zeichen), im Prozess zwischengespeichert."""
    global _cached
    if _cached is None:
        override = os.environ.get("NC_DEVICE_ID", "").strip()
        if override:
            _cached = override.lower() if is_valid(override.lower()) else from_key(override)
            return _cached
        key = machine_key()
        _cached = from_key(key) if key else _fallback(fallback_path or default_fallback_path())
    return _cached


def is_valid(value) -> bool:
    return isinstance(value, str) and bool(ID_RE.match(value))


def reset_cache() -> None:
    """Nur für Tests."""
    global _cached
    _cached = None
