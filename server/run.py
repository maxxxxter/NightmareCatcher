"""Startpunkt für den NightmareCatcher-Server.

Läuft mit Tray-Symbol in der Windows-Taskleiste: Rechtsklick bietet
"Dashboard öffnen" und "Beenden". Ohne pystray (oder ohne Desktop) läuft der
Server klassisch blockierend in der Konsole.

Nutzung:
    python run.py                      # config.yaml optional (Standard: Port 8000)
    python run.py --no-browser         # ohne automatisches Browserfenster
    python run.py --no-tray            # ohne Tray-Symbol
    python run.py --browser            # Oberfläche im Browser statt im eigenen Fenster
    python run.py --window             # nur intern: Fenster-Prozess (nc.desktop.window, P15)
    NightmareCatcher-Server.exe service install|uninstall|start|stop|restart|status
                                       # Dauerdienst verwalten (P16, docs/dienst.md)
    NightmareCatcher-Server.exe --service
                                       # nur für den Windows-Dienststeuerungs-Manager

Startadapter (P16): Desktop (nc.launch.desktop) und Windows-Dienst
(nc.launch.winservice) laufen über denselben Kern (nc.launch.core.CoreRunner).
Ist ein Dienst eingerichtet, wird der Desktop-Start zum Tray-Client ohne eigenen Kern.

Eigenes Fenster (P15): "Dashboard öffnen" startet nach Einstellung ui_open_mode
(Standard "window") einen zweiten Prozess derselben EXE mit --window (pywebview,
WebView2). Fehlt das, öffnet sich der Browser. Ablauf: nc.desktop.launcher.

Ausbaustufe (Konzept 2.1): Ab Werk bindet der Server nur an 127.0.0.1 (Stufe 1).
Mit dem Schalter "Server-Modul" (Einstellung server_module_enabled) bindet er an
server.host aus config.yaml (Standard 0.0.0.0) und nimmt Agenten an. Ein
Umschalten bindet ohne Programmneustart neu. Die Oberfläche öffnet sich über
/session/start mit einem einmaligen Start-Token (core.session).
    NETDIAG_CONFIG=pfad.yaml python run.py
    NC_DATA_DIR=ordner python run.py   # Datenordner übersteuern
"""
from __future__ import annotations

import sys

import nc  # noqa: F401 - hängt common/ in sys.path ein


def main() -> None:
    if "--window" in sys.argv:
        # Fenster-Prozess (P15): kein Server, keine DB - nur die Web-Ansicht.
        from nc.desktop import window
        sys.exit(window.main())
    argv = sys.argv[1:]
    if argv[:1] == ["service"]:
        from nc.launch import elevate, service_admin
        elevate.attach_parent_console()
        elevate.utf8_output()
        try:
            code = service_admin.main(argv[1:])
        except BaseException as e:  # noqa: BLE001 - nie mit Fehlerdialog der EXE hängen bleiben
            if isinstance(e, SystemExit):
                raise
            code = 1
        sys.exit(code)
    if "--service" in argv:
        from nc.launch import winservice
        winservice.run_dispatcher()
        return
    from nc.launch import desktop
    desktop.main(argv)


if __name__ == "__main__":
    main()
