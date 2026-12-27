"""Oberfläche öffnen: eigenes Fenster (zweiter Prozess) oder Browser (P15).

Gebrauch im Desktop-Startadapter (heute ``run.py``, später der Tray-Adapter aus P16)::

    from nc.core import session
    from nc.desktop.launcher import UiLauncher

    launcher = UiLauncher(lambda: session.launch_url("http://127.0.0.1:8000"),
                          mode=lambda: settings.get("ui_open_mode"))
    launcher.open()      # Programmstart, Tray „Dashboard öffnen“
    launcher.close()     # Tray „Beenden“

Ablauf von ``open()`` im Modus ``window``:
1. Läuft schon ein Fenster, bekommt es ``{"cmd": "show"}`` und holt sich nach vorn.
2. Sonst startet ``<EXE> --window`` (bzw. ``python run.py --window``) ohne Konsole.
   Die Start-Adresse mit dem einmaligen Start-Token (120 s gültig) geht als erste
   Zeile über **stdin**, nie über die Kommandozeile (dort sähe sie jeder Prozess).
3. Der Fenster-Prozess meldet auf stdout ``ready`` (Seite geladen) oder
   ``fail <grund>`` (kein pywebview, keine WebView2-Laufzeit, ...). Bei ``fail``,
   vorzeitigem Ende oder ohne ``ready`` nach ``READY_TIMEOUT`` Sekunden öffnet sich
   stattdessen der Browser mit einem frischen Start-Token.

``launch_url`` ist eine Funktion, damit jeder Aufruf ein frisches Token bekommt. Der
Dienst-Fall aus P16 reicht hier eine eigene Funktion herein, die das Start-Token beim
Dienst abholt.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from typing import Callable, Optional, Sequence

log = logging.getLogger("nc.desktop")

MODE_WINDOW = "window"
MODE_BROWSER = "browser"
MODES = (MODE_WINDOW, MODE_BROWSER)
WINDOW_FLAG = "--window"
READY_TIMEOUT = 30.0

_active: Optional["UiLauncher"] = None   # zuletzt angelegter Launcher dieses Prozesses


def active() -> Optional["UiLauncher"]:
    """Launcher des Desktop-Startadapters, falls einer läuft (sonst None, z. B. als Dienst)."""
    return _active


def window_supported() -> bool:
    """pywebview ist installiert (ob WebView2 vorhanden ist, zeigt erst der Fenster-Prozess)."""
    import importlib.util
    try:
        return importlib.util.find_spec("webview") is not None
    except (ImportError, ValueError):
        return False


def window_command(entry_script: Optional[str] = None) -> list[str]:
    """Befehl für den Fenster-Prozess: gebaute EXE startet sich selbst, sonst run.py."""
    if getattr(sys, "frozen", False):
        return [sys.executable, WINDOW_FLAG]
    script = entry_script or os.path.abspath(sys.argv[0])
    return [sys.executable, script, WINDOW_FLAG]


class UiLauncher:
    def __init__(self, launch_url: Callable[[], str], mode: Callable[[], Optional[str]] = lambda: MODE_WINDOW,
                 *, command: Optional[Sequence[str]] = None, title: str = "NightmareCatcher",
                 background: str = "#0b0f17", open_browser: Callable[[str], object] = webbrowser.open,
                 register: bool = True) -> None:
        self._launch_url = launch_url
        self._mode = mode
        self._command = list(command) if command else window_command()
        self._title = title
        self._background = background
        self._open_browser = open_browser
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._window_failed = False       # einmal ohne Fenster: in dieser Sitzung Browser nehmen
        self.last_result: Optional[str] = None   # "window", "browser", "fail <grund>" (für Tests/Log)
        if register:
            global _active
            _active = self

    # --- öffentlich ---------------------------------------------------------

    def mode(self) -> str:
        try:
            m = self._mode()
        except Exception:  # noqa: BLE001 - Einstellungen nicht lesbar: Standard
            m = None
        return m if m in MODES else MODE_WINDOW

    def window_open(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def open(self, mode: Optional[str] = None) -> str:
        """Oberfläche zeigen. Rückgabe: "window" (Fenster gestartet/nach vorn) oder "browser"."""
        mode = mode or self.mode()
        if mode == MODE_WINDOW and not self._window_failed:
            with self._lock:
                proc = self._proc
                if proc is not None and proc.poll() is None:
                    if self._send(proc, {"cmd": "show"}):
                        return MODE_WINDOW
                started = self._start_window()
            if started:
                return MODE_WINDOW
        self.open_browser()
        return MODE_BROWSER

    def open_browser(self) -> None:
        self._open_browser(self._launch_url())
        self.last_result = MODE_BROWSER

    def close(self, timeout: float = 3.0) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        self._send(proc, {"cmd": "quit"})
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            proc.kill()

    # --- intern ---------------------------------------------------------------

    def _start_window(self) -> bool:
        kw: dict = {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            proc = subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1, **kw)
        except OSError as e:
            log.warning("Fenster-Prozess startet nicht (%s) - öffne Browser", e)
            self._window_failed = True
            return False
        hello = {"url": self._launch_url(), "title": self._title, "background": self._background}
        if not self._send(proc, hello):
            proc.kill()
            self._window_failed = True
            return False
        self._proc = proc
        threading.Thread(target=self._watch, args=(proc,), daemon=True, name="nc-window-watch").start()
        return True

    @staticmethod
    def _send(proc: subprocess.Popen, msg: dict) -> bool:
        try:
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            return True
        except (OSError, ValueError, AttributeError):
            return False

    def _watch(self, proc: subprocess.Popen) -> None:
        """Liest die Antwort des Fenster-Prozesses; ohne „ready“ öffnet sich der Browser."""
        ready = threading.Event()
        done = threading.Event()          # Fehler gemeldet oder stdout zu (Prozess beendet)
        reason: list[str] = []

        def reader() -> None:
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if line == "ready":
                        ready.set()
                    elif line.startswith("fail") and not ready.is_set():
                        reason.append(line[4:].strip() or "unbekannt")
                        break
            except (OSError, ValueError):
                pass
            finally:
                done.set()

        threading.Thread(target=reader, daemon=True, name="nc-window-reader").start()
        step, waited = 0.1, 0.0
        while waited < READY_TIMEOUT and not ready.is_set() and not done.is_set():
            ready.wait(step)
            waited += step
        if ready.is_set():
            self.last_result = MODE_WINDOW
            log.info("Eigenes Fenster geöffnet")
            return
        with self._lock:
            # close() (Tray „Beenden“) hat den Prozess schon abgemeldet: absichtlich beendet,
            # kein Browser als Ersatz.
            intentional = self._proc is not proc
            if not intentional:
                self._proc = None
        if proc.poll() is None:
            proc.kill()
        if intentional:
            self.last_result = "closed"
            return
        why = reason[0] if reason else ("Fenster-Prozess beendet" if done.is_set() else "keine Antwort")
        self.last_result = f"fail {why}"
        log.warning("Eigenes Fenster nicht verfügbar (%s) - öffne Browser", why)
        self._window_failed = True
        self.open_browser()
