"""Windows-Hilfen für die Dienst-Verwaltung (P16). Auf anderen Systemen wirkungslos."""
from __future__ import annotations

import subprocess
import sys
from typing import Optional, Sequence


def is_windows() -> bool:
    return sys.platform == "win32"


def is_admin() -> bool:
    if not is_windows():
        return False
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def self_command() -> list[str]:
    """Aufruf des laufenden Programms (EXE oder python + run.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    from pathlib import Path
    run_py = Path(__file__).resolve().parents[2] / "run.py"
    return [sys.executable, str(run_py)]


STILL_RUNNING = -259   # Wartezeit abgelaufen, der erhöhte Prozess läuft noch


def run_elevated(args: Sequence[str], wait_seconds: Optional[float] = None) -> Optional[int]:
    """Startet das eigene Programm mit Administratorrechten (UAC-Abfrage) und wartet.

    Gibt den Exit-Code zurück, None wenn der Nutzer die UAC-Abfrage abgelehnt hat
    oder kein Windows vorliegt."""
    if not is_windows():
        return None
    import ctypes
    from ctypes import wintypes

    cmd = self_command()
    exe, params = cmd[0], subprocess.list2cmdline(cmd[1:] + list(args))

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR),
                    ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.nShow = SW_HIDE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None                                   # abgelehnt (ERROR_CANCELLED) o. Ä.
    kernel32 = ctypes.windll.kernel32
    INFINITE, WAIT_OBJECT_0 = 0xFFFFFFFF, 0
    timeout = INFINITE if wait_seconds is None else int(wait_seconds * 1000)
    try:
        # Ohne Frist warten: Die Einrichtung zieht die DB um; wer vorher aufhört zu warten,
        # darf den Desktop-Kern nicht neu starten (der Einrichter arbeitet noch).
        if kernel32.WaitForSingleObject(info.hProcess, wintypes.DWORD(timeout)) != WAIT_OBJECT_0:
            return STILL_RUNNING
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            return None
        return int(code.value)
    finally:
        kernel32.CloseHandle(info.hProcess)


def utf8_output() -> None:
    """stdout/stderr auf UTF-8 mit Ersatzzeichen stellen (Windows-Konsole/Pipe ist oft cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - None oder kein TextIOWrapper
            pass


def attach_parent_console() -> None:
    """Die EXE ist ohne Konsole gebaut. Aus PowerShell/cmd aufgerufen sollen
    ``service install`` & Co. trotzdem Ausgaben zeigen: an die Konsole des
    Aufrufers hängen, falls es eine gibt."""
    if not is_windows() or (sys.stdout is not None and sys.stderr is not None):
        return
    import ctypes
    try:
        if ctypes.windll.kernel32.AttachConsole(-1):   # ATTACH_PARENT_PROCESS
            out = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = out
    except Exception:  # noqa: BLE001
        pass


def current_user() -> Optional[str]:
    """DOMÄNE\\Name des angemeldeten Nutzers (für die Leserechte am Datenordner)."""
    import os
    name = os.environ.get("USERNAME")
    if not name:
        return None
    domain = os.environ.get("USERDOMAIN")
    return f"{domain}\\{name}" if domain else name
