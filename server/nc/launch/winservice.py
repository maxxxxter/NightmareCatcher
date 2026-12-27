"""Dienst-Adapter (P16): NightmareCatcher als Windows-Dienst.

Die EXE wird vom Dienststeuerungs-Manager (SCM) mit ``--service`` gestartet und
läuft dann ohne Anmeldung, ohne Tray und ohne Browser. Sie nutzt denselben Kern
(launch.core.CoreRunner) wie das Desktop-Programm, nur mit dem Datenordner
``%ProgramData%\\NightmareCatcher``. Stoppen (auch beim Herunterfahren) beendet
uvicorn sauber; die Loops enden über den Lifespan der App.

Eingerichtet wird der Dienst mit ``service install`` (launch.service_admin).
"""
from __future__ import annotations

import subprocess
import sys
import threading
from typing import Optional

from nc.launch import paths

SERVICE_NAME = paths.SERVICE_NAME
DISPLAY_NAME = "NightmareCatcher"
DESCRIPTION = ("Ursachensuche im Heimnetz: misst dauerhaft, auch ohne Anmeldung, "
               "und meldet Störungen (NightmareCatcher Server-Modul).")

_STATES = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running",
           5: "continue_pending", 6: "pause_pending", 7: "paused"}


def is_supported() -> bool:
    return sys.platform == "win32"


def query_state(name: str = SERVICE_NAME) -> Optional[str]:
    """Zustand des Dienstes oder None, wenn er nicht eingerichtet ist (oder kein Windows)."""
    if not is_supported():
        return None
    try:
        import win32serviceutil
        try:
            status = win32serviceutil.QueryServiceStatus(name)
        except Exception as e:  # noqa: BLE001 - pywintypes.error
            if getattr(e, "winerror", None) == 1060:     # ERROR_SERVICE_DOES_NOT_EXIST
                return None
            raise
        return _STATES.get(status[1], str(status[1]))
    except ImportError:
        pass
    # Ohne pywin32 (Start aus dem Quellcode): sc.exe fragen.
    try:
        out = subprocess.run(["sc", "query", name], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return None
    return parse_sc_query(out.stdout, out.returncode)


def parse_sc_query(stdout: str, returncode: int) -> Optional[str]:
    if returncode == 1060:
        return None
    for line in stdout.splitlines():
        if "STATE" in line.upper() and ":" in line:
            parts = line.split(":", 1)[1].split()
            if parts and parts[0].isdigit():
                return _STATES.get(int(parts[0]), parts[0])
    return None if returncode else "unknown"


def _service_class():
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil

    class NightmareCatcherService(win32serviceutil.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = DISPLAY_NAME
        _svc_description_ = DESCRIPTION

        def __init__(self, args):
            super().__init__(args)
            self._stop_event = win32event.CreateEvent(None, 0, 0, None)
            self.runner = None
            self.stop_requested = False

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING, waitHint=30000)
            self.stop_requested = True     # auch für einen Stopp, während der Kern noch vorbereitet
            if self.runner is not None:
                self.runner.stop()
            win32event.SetEvent(self._stop_event)

        def SvcShutdown(self):          # Windows fährt herunter: DB sauber schließen
            self.SvcStop()

        def SvcDoRun(self):
            servicemanager.LogMsg(servicemanager.EVENTLOG_INFORMATION_TYPE, servicemanager.PYS_SERVICE_STARTED,
                                  (self._svc_name_, ""))
            try:
                run_service_core(self)
            except Exception as e:  # noqa: BLE001
                import os
                import traceback
                traceback.print_exc()
                servicemanager.LogErrorMsg(f"NightmareCatcher-Dienst beendet mit Fehler: {e!r}")
                # Prozess hart beenden statt SERVICE_STOPPED zu melden: Für den SCM ist das
                # ein Absturz, und er startet laut Wiederanlauf-Regel neu (service_admin).
                try:
                    sys.stderr.flush()
                finally:
                    os._exit(1)

    return NightmareCatcherService


def run_service_core(svc) -> None:
    """Kern im Dienst: Datenordner, Log, CoreRunner. Läuft im SvcDoRun-Thread."""
    import logging
    import os

    from nc.launch.core import CoreRunner, redirect_output_to_log

    data_dir = paths.data_dir(paths.MODE_SERVICE)
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(data_dir)                        # SCM startet in C:\Windows\System32
    redirect_output_to_log(data_dir)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr, force=True)
    runner = CoreRunner(mode=paths.MODE_SERVICE, data_dir=data_dir)
    # Erst veröffentlichen, dann vorbereiten: Ein Stopp während prepare() (DB-Start kann dauern)
    # setzt so den Stopp-Merker des Kerns, und serve() kehrt sofort zurück.
    svc.runner = runner
    if getattr(svc, "stop_requested", False):
        runner.stop()
    runner.prepare()
    if getattr(svc, "stop_requested", False):
        runner.stop()
    t = threading.Thread(target=runner.serve, name="nc-core", daemon=True)
    t.start()
    t.join()
    runner.close()
    if runner.failed is not None and not runner._quit.is_set():
        raise RuntimeError(f"Kern beendet: {runner.failed!r}")
    if not runner._quit.is_set():
        # uvicorn hat sich ohne Stopp-Auftrag beendet (z. B. Port belegt): als Fehler melden,
        # damit der SCM laut Wiederanlauf-Regel neu startet.
        raise RuntimeError("Kern hat sich unerwartet beendet (Port belegt?)")


def run_dispatcher() -> None:
    """Einstieg, wenn der SCM die EXE mit --service startet."""
    import servicemanager
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(_service_class())
    servicemanager.StartServiceCtrlDispatcher()
