"""Desktop-Adapter (P16): Programmstart am angemeldeten PC.

Zwei Betriebsarten:

1. **Kern im eigenen Prozess** (Stufe 1, und Stufe 2 ohne Dienst): wie bisher mit
   Tray-Symbol („Dashboard öffnen“, „Beenden“) und Browser. Unter Windows kommt der
   Menüpunkt „Als Dauerdienst einrichten …“ hinzu: Kern stoppen, Einrichtung mit
   UAC-Abfrage starten (service_admin), danach Tray-Client werden. Bei Fehlern oder
   abgelehnter UAC-Abfrage läuft der Kern hier einfach weiter. Dieselbe Übergabe
   stößt ``POST /api/v2/admin/service/install`` an (Knopf in der Oberfläche, P15).
2. **Tray-Client** (ein Dienst ist eingerichtet): kein eigener Kern, keine DB. Das
   Tray-Symbol öffnet die Oberfläche des Dienstes (Start-Adresse über uikey.py),
   zeigt den Dienst-Zustand und kann ihn neu starten (UAC).

Ohne pystray (oder mit --no-tray) läuft der Kern blockierend wie früher.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from nc.launch import elevate, paths, uikey, winservice
from nc.launch.core import CoreRunner, redirect_output_to_log

log = logging.getLogger("nc.launch.desktop")


def _tray_available() -> bool:
    try:
        import pystray  # noqa: F401
        from ncommon.tray import make_icon_image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def window_background(theme: Optional[str]) -> str:
    """Hintergrund des Fensters bis zum ersten Zeichnen (kein weißes Aufblitzen)."""
    return {"hell": "#eef1f5", "radler": "#080f18"}.get(theme or "", "#0b0f17")


def service_installed() -> bool:
    if os.environ.get("NC_DATA_DIR"):
        return False          # ausdrücklicher Datenordner: immer eigener Kern (Tests, portabel)
    return winservice.query_state() is not None


def main(argv: list[str]) -> None:
    # Erst entscheiden, dann Logdatei öffnen: Der Tray-Client läuft oft aus dem
    # geschützten %ProgramFiles%-Ordner, dort darf der Nutzer nicht schreiben.
    if "--no-service-client" not in argv and service_installed():
        redirect_output_to_log(paths.user_log_dir(), fallback=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        TrayClient(argv).run()
        return
    data_dir = paths.data_dir(paths.MODE_DESKTOP)
    if getattr(sys, "frozen", False):
        data_dir.mkdir(parents=True, exist_ok=True)   # NC_DATA_DIR kann auf einen neuen Ordner zeigen
        os.chdir(data_dir)
    redirect_output_to_log(data_dir, fallback=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    DesktopApp(argv, data_dir).run()


class DesktopApp:
    def __init__(self, argv: list[str], data_dir: Path):
        self.argv = argv
        self.data_dir = data_dir
        self.runner: Optional[CoreRunner] = None
        self.thread: Optional[threading.Thread] = None
        self.icon = None
        self.client: Optional[TrayClient] = None     # nach Übergabe an den Dienst
        self._handover_lock = threading.Lock()
        self.launcher = None                           # eigenes Fenster oder Browser (P15)

    # Kern ------------------------------------------------------------------------

    def _start_core(self) -> None:
        self.runner = CoreRunner(mode=paths.MODE_DESKTOP, data_dir=self.data_dir)
        self.runner.prepare()
        if elevate.is_windows():
            from nc.core import runtime
            runtime.set_install_handler(self.handover_to_service)

    def _make_launcher(self):
        from nc.core import session
        from nc.desktop.launcher import MODE_BROWSER, UiLauncher
        from nc.settings import store
        force_browser = "--browser" in self.argv

        def mode():
            return MODE_BROWSER if force_browser else store.get("ui_open_mode")

        def url() -> str:
            # Frisches Start-Token je Öffnen: nur die eigene Oberfläche bekommt die Sitzung.
            return session.launch_url(self.runner.ui_base_url)

        try:
            theme = store.get("theme")
        except Exception:  # noqa: BLE001
            theme = None
        return UiLauncher(url, mode=mode, background=window_background(theme))

    def open_ui(self) -> None:
        if self.client is not None:
            self.client.open_ui()
        elif self.runner is not None and self.launcher is not None:
            self.launcher.open()

    def run(self) -> None:
        self._start_core()
        self.launcher = self._make_launcher()
        if "--no-browser" not in self.argv:
            threading.Timer(1.5, self.open_ui).start()
        if "--no-tray" in self.argv or not _tray_available():
            self._run_without_tray()
            return
        self.thread = threading.Thread(target=self.runner.serve, daemon=True, name="nc-core")
        self.thread.start()
        self._run_tray()
        if self.runner is not None:
            self.runner.stop()
        if self.thread is not None:
            self.thread.join(timeout=10)
        if self.runner is not None:
            self.runner.close()

    def _run_without_tray(self) -> None:
        """Ohne Tray hält der Haupt-Thread den Prozess am Leben, auch während einer
        Übergabe an den Dienst (API) und mit dem Ersatzkern, falls sie scheitert."""
        self.runner.serve()
        last = None
        while True:
            while self._handover_lock.locked():
                time.sleep(0.2)
            if self.client is not None:          # Dienst läuft: dieser Prozess wird nicht gebraucht
                return
            t = self.thread
            if t is None or t is last:
                break
            last = t
            t.join()                              # Ersatzkern nach gescheiterter Übergabe
        if self.runner is not None:
            self.runner.close()

    # Tray ------------------------------------------------------------------------

    def _run_tray(self) -> None:
        import pystray
        from ncommon.tray import make_icon_image

        def quit_(icon, item) -> None:
            for launcher in (self.launcher, self.client.launcher if self.client else None):
                if launcher is not None:
                    launcher.close()
            if self.runner is not None:
                self.runner.stop()
            icon.stop()

        items = [
            pystray.MenuItem("Dashboard öffnen", lambda i, it: self.open_ui(), default=True),
        ]
        if elevate.is_windows():
            items.append(pystray.MenuItem("Als Dauerdienst einrichten …",
                                          lambda i, it: threading.Thread(target=self.handover_to_service,
                                                                         daemon=True).start(),
                                          visible=lambda it: self.client is None))
        items.append(pystray.MenuItem(lambda it: self.client.state_label() if self.client else "",
                                      None, enabled=False, visible=lambda it: self.client is not None))
        items.append(pystray.MenuItem("Dienst neu starten", lambda i, it: self.client and self.client.restart(),
                                      visible=lambda it: self.client is not None))
        items.append(pystray.MenuItem("Beenden", quit_))
        self.icon = pystray.Icon("NightmareCatcher", make_icon_image(),
                                 f"NightmareCatcher ({self.runner.ui_base_url})", menu=pystray.Menu(*items))

        def watchdog() -> None:
            # Stirbt der Kern (z. B. Port belegt), darf kein verwaistes Tray-Symbol bleiben.
            # Ausnahme: Übergabe an den Dienst, dann bleibt das Symbol als Tray-Client.
            while True:
                t = self.thread
                if t is None:
                    return
                t.join(timeout=1)
                if t.is_alive():
                    continue
                if self.client is not None:
                    return
                if self._handover_lock.locked() or self.thread is not t:
                    time.sleep(0.5)
                    continue
                print("Server-Thread beendet - Tray-Symbol wird entfernt. "
                      "Falls unerwartet: Läuft bereits eine andere Instanz auf dem Port?", flush=True)
                if self.launcher is not None:
                    self.launcher.close()
                try:
                    self.icon.stop()
                except Exception:  # noqa: BLE001
                    pass
                return

        threading.Thread(target=watchdog, daemon=True).start()
        self.icon.run()

    def _notify(self, msg: str) -> None:
        print(msg, flush=True)
        try:
            if self.icon is not None:
                self.icon.notify(msg, "NightmareCatcher")
        except Exception:  # noqa: BLE001
            pass

    # Übergabe an den Dienst --------------------------------------------------------

    def handover_to_service(self) -> bool:
        """Kern stoppen, Dienst per UAC einrichten (mit Umzug der Daten), Tray-Client werden.
        Gibt True zurück, wenn der Dienst läuft."""
        if not self._handover_lock.acquire(blocking=False):
            return False
        try:
            from nc.core import runtime
            runner, thread = self.runner, self.thread
            self._notify("NightmareCatcher wird als Dauerdienst eingerichtet …")
            if self.launcher is not None:
                self.launcher.close()            # Fenster gehört zum Kern, der gleich endet
            if runner is not None:
                runner.stop()
                if thread is not None:
                    thread.join(timeout=20)
                # Ohne Tray läuft serve() im Haupt-Thread (self.thread ist None): auch dann
                # erst das Ende samt Aufräumen abwarten, bevor die DB geschlossen und umgezogen wird.
                if not runner.wait_finished(timeout=30):
                    self._notify("Server beendet sich nicht – Einrichtung abgebrochen.")
                    return False
                runner.close()
            args = ["service", "install", "--from-dir", str(self.data_dir)]
            if runner is not None and runner.cfg is not None:
                # tatsächlich genutzte Dateien (NETDIAG_CONFIG kann woanders hinzeigen)
                args += ["--from-db", str(Path(runner.cfg.database.path).resolve())]
                if Path(runner.config_path).is_file():
                    args += ["--from-config", str(Path(runner.config_path).resolve())]
            user = elevate.current_user()
            if user:
                args += ["--ui-user", user]
            code = elevate.run_elevated(args)
            if code == 0:
                runtime.set_install_handler(None)
                self.runner = None
                self.client = TrayClient(self.argv, icon=self.icon)
                if self.icon is not None:
                    self.icon.title = "NightmareCatcher (Dienst)"
                    self.icon.update_menu()
                self._notify("NightmareCatcher läuft jetzt als Dienst – auch ohne Anmeldung.")
                if self.icon is not None:
                    threading.Timer(1.0, self.open_ui).start()
                elif "--no-browser" not in self.argv:
                    # Ohne Tray endet dieser Prozess gleich: Browser statt Fenster (das Fenster
                    # endete mit ihm, siehe TrayClient.run).
                    from nc.desktop.launcher import MODE_BROWSER
                    try:
                        self.client.launcher.open(mode=MODE_BROWSER)
                    except uikey.LaunchError as e:
                        self._notify(f"Oberfläche nicht erreichbar: {e}")
                return True
            if code == elevate.STILL_RUNNING:
                # Einrichter läuft noch (zieht ggf. die DB um): keinen Ersatzkern starten.
                self._notify("Einrichtung läuft noch – bitte warten und NightmareCatcher danach neu starten. "
                             f"Details in {paths.program_data_dir() / 'service-admin.log'}")
                return False
            reason = ("Administratorrechte abgelehnt" if code is None
                      else f"Fehler {code}, Details in {paths.program_data_dir() / 'service-admin.log'}")
            self._notify(f"Dienst nicht eingerichtet ({reason}). NightmareCatcher läuft weiter wie bisher.")
            # Kern hier wieder starten
            self._start_core()
            self.thread = threading.Thread(target=self.runner.serve, daemon=True, name="nc-core")
            self.thread.start()
            return False
        finally:
            self._handover_lock.release()


class TrayClient:
    """Tray-Symbol ohne eigenen Kern: spricht den Dienst an."""

    def __init__(self, argv: list[str], icon=None):
        from nc.desktop.launcher import MODE_BROWSER, UiLauncher
        self.argv = argv
        self.icon = icon
        self.data_dir = paths.program_data_dir()
        force_browser = "--browser" in argv
        # Die Einstellung ui_open_mode liegt in der DB des Dienstes; ohne Zugriff gilt der
        # Standard (eigenes Fenster), --browser erzwingt den Browser.
        self._prefetched: str | None = None
        self.launcher = UiLauncher(self._launch_url,
                                   mode=lambda: MODE_BROWSER if force_browser else None)

    def _launch_url(self) -> str:
        # Einmal-Adresse aus open_ui zuerst verwenden; später (z. B. Browser-Ersatz, wenn das
        # Fenster nicht startet) eine frische holen, weil Start-Token nur einmal gelten.
        url, self._prefetched = self._prefetched, None
        return url if url is not None else uikey.launch_url_from(self.data_dir)

    def state_label(self) -> str:
        state = winservice.query_state()
        return {"running": "Dienst läuft", "stopped": "Dienst gestoppt", None: "Dienst nicht eingerichtet"}.get(
            state, f"Dienst: {state}")

    def _notify(self, msg: str) -> None:
        print(msg, flush=True)
        try:
            if self.icon is not None:
                self.icon.notify(msg, "NightmareCatcher")
        except Exception:  # noqa: BLE001
            pass

    def open_ui(self) -> None:
        # Erst beim Dienst anmelden, dann das Fenster starten: schlägt die Anmeldung fehl,
        # bleibt kein wartender Fenster-Prozess zurück.
        try:
            self._prefetched = uikey.launch_url_from(self.data_dir)
            self.launcher.open()
        except uikey.LaunchError as e:
            self._prefetched = None
            self._notify(f"Oberfläche nicht erreichbar: {e} ({self.state_label()})")

    def _quit(self, icon) -> None:
        self.launcher.close()
        icon.stop()

    def restart(self) -> None:
        def work():
            code = elevate.run_elevated(["service", "restart"])
            self._notify("Dienst neu gestartet." if code == 0 else
                         "Dienst nicht neu gestartet" + (" (abgelehnt)." if code is None else f" (Fehler {code})."))
            if self.icon is not None:
                self.icon.update_menu()
        threading.Thread(target=work, daemon=True).start()

    def run(self) -> None:
        if "--no-tray" in self.argv or not _tray_available():
            # Ohne Tray: nur die Oberfläche des Dienstes öffnen und beenden. Immer im Browser:
            # Ein Fenster-Prozess endete mit diesem Prozess (stdin zu).
            if "--no-browser" not in self.argv:
                from nc.desktop.launcher import MODE_BROWSER
                try:
                    self.launcher.open(mode=MODE_BROWSER)
                except uikey.LaunchError as e:
                    self._notify(f"Oberfläche nicht erreichbar: {e}")
            return
        if "--no-browser" not in self.argv:
            threading.Timer(0.5, self.open_ui).start()
        import pystray
        from ncommon.tray import make_icon_image

        self.icon = pystray.Icon(
            "NightmareCatcher", make_icon_image(), "NightmareCatcher (Dienst)",
            menu=pystray.Menu(
                pystray.MenuItem("Dashboard öffnen", lambda i, it: self.open_ui(), default=True),
                pystray.MenuItem(lambda it: self.state_label(), None, enabled=False),
                pystray.MenuItem("Dienst neu starten", lambda i, it: self.restart()),
                pystray.MenuItem("Tray-Symbol beenden (Dienst läuft weiter)", lambda i, it: self._quit(i)),
            ))
        self.icon.run()
