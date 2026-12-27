"""Startpunkt für den NightmareCatcher-Server.

Läuft mit Tray-Symbol in der Windows-Taskleiste: Rechtsklick bietet
"Dashboard öffnen" und "Beenden". Ohne pystray (oder ohne Desktop) läuft der
Server klassisch blockierend in der Konsole.

Nutzung:
    python run.py                      # config.yaml optional (Standard: Port 8000)
    python run.py --no-browser         # ohne automatisches Browserfenster
    python run.py --no-tray            # ohne Tray-Symbol (z.B. als Dienst)
    python run.py --browser            # Oberfläche im Browser statt im eigenen Fenster
    python run.py --window             # nur intern: Fenster-Prozess (nc.desktop.window)

Ausbaustufe (Konzept 2.1): Ab Werk bindet der Server nur an 127.0.0.1 (Stufe 1).
Mit dem Schalter "Server-Modul" (Einstellung server_module_enabled) bindet er an
server.host aus config.yaml (Standard 0.0.0.0) und nimmt Agenten an. Ein
Umschalten bindet ohne Programmneustart neu. Die Oberfläche öffnet sich über
/session/start mit einem einmaligen Start-Token (core.session).

Eigenes Fenster (P15): "Dashboard öffnen" startet nach Einstellung ui_open_mode
(Standard "window") einen zweiten Prozess derselben EXE mit --window (pywebview,
WebView2). Fehlt das, öffnet sich der Browser. Ablauf: nc.desktop.launcher.
    NETDIAG_CONFIG=pfad.yaml python run.py
"""
from __future__ import annotations

import os
import sys
import threading
import time
import logging

import uvicorn

import nc  # noqa: F401 - hängt common/ in sys.path ein
from nc.core.config import load_config


REBIND_CHECK_SECONDS = 2.0


def _loopback_socket(host: str, port: int):
    """Zusätzlicher Socket auf 127.0.0.1, wenn die Bindung ihn nicht schon abdeckt.

    Die Oberfläche öffnet sich immer über http://127.0.0.1 (nur dort gilt die lokale
    Sitzung). Bindet das Server-Modul an eine konkrete LAN-Adresse oder an ::1/::,
    fehlt sonst der Loopback-Zugang. Bei ``::`` mit Dual-Stack ist 127.0.0.1 schon
    abgedeckt; das Binden schlägt dann fehl und wird übergangen.
    """
    import socket
    if host in ("0.0.0.0", "127.0.0.1", "localhost"):
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        # Wie uvicorns eigener Socket: nach dem Neubinden blockieren Verbindungen in
        # TIME_WAIT sonst den Port. (Windows bindet trotz TIME_WAIT; dort würde
        # SO_REUSEADDR fremden Prozessen das Mitbinden erlauben.)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(2048)
        sock.set_inheritable(True)
        return sock
    except OSError:
        sock.close()
        return None


def _window_background(theme: str) -> str:
    """Hintergrund des Fensters bis zum ersten Zeichnen (kein weißes Aufblitzen)."""
    return {"hell": "#eef1f5", "radler": "#080f18"}.get(theme or "", "#0b0f17")


def main() -> None:
    if "--window" in sys.argv:
        # Fenster-Prozess (P15): kein Server, keine DB - nur die Web-Ansicht.
        from nc.desktop import window
        sys.exit(window.main())

    # Bei --noconsole-EXE-Builds gibt es kein stdout/stderr - Logausgaben
    # landen dann in einer Logdatei neben der EXE statt ins Leere zu laufen.
    if getattr(sys, "frozen", False) and (sys.stdout is None or sys.stderr is None):
        log_file = open("nightmarecatcher-server.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log_file

    cfg_path = os.environ.get("NETDIAG_CONFIG", "config.yaml")
    cfg = load_config(cfg_path)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # DB vor dem Binden öffnen: die Ausbaustufe (Server-Modul an/aus) steht in den Einstellungen.
    from nc import db
    from nc.core import capabilities, session
    from nc.settings import store
    db.init(cfg.database.path)
    store.seed_from_bootstrap(cfg)

    from nc.app import create_app
    app = create_app(cfg, init_db=False)
    port = cfg.server.port
    url = f"http://127.0.0.1:{port}"     # die eigene Oberfläche läuft immer über Loopback

    # Frisches Start-Token je Öffnen: nur die eigene Oberfläche bekommt die Sitzung.
    from nc.desktop.launcher import MODE_BROWSER, UiLauncher
    force_browser = "--browser" in sys.argv

    def ui_mode() -> str:
        return MODE_BROWSER if force_browser else store.get("ui_open_mode")

    launcher = UiLauncher(lambda: session.launch_url(url), mode=ui_mode,
                          background=_window_background(store.get("theme")))

    def open_ui() -> None:
        launcher.open()

    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, open_ui).start()

    state = {"server": None, "rebind": False, "quit": False}

    def serve_forever() -> None:
        """Bindet je nach Stufe an 127.0.0.1 oder die LAN-Adresse und bindet neu, wenn
        sich der Schalter server_module_enabled ändert (ohne Programmneustart)."""
        while not state["quit"]:
            host = capabilities.desired_bind_host(cfg.server.host)
            uv_config = uvicorn.Config(app, host=host, port=port)
            # Erst nach uvicorn.Config (das richtet die Logger ein): Tokens nicht im Klartext loggen.
            from nc.core import logfilter
            logfilter.install()
            server = uvicorn.Server(uv_config)
            state["server"], state["rebind"] = server, False
            sockets = [uv_config.bind_socket()]
            extra = _loopback_socket(host, port)   # eigene Oberfläche bleibt über 127.0.0.1 erreichbar
            if extra is not None:
                sockets.append(extra)
            capabilities.set_current_bind(host, port, cfg.server.host)
            print(f"NightmareCatcher: {'Server-Modul an' if host != capabilities.LOOPBACK_BIND else 'nur dieser PC'}"
                  f" - gebunden an {host}:{port}{' und 127.0.0.1' if extra is not None else ''}")
            server.run(sockets=sockets)
            capabilities.set_current_bind(None)
            if not state["rebind"]:
                break

    def rebind_watch() -> None:
        while not state["quit"]:
            time.sleep(REBIND_CHECK_SECONDS)
            server = state["server"]
            if server is not None and server.started and capabilities.restart_required():
                print("Server-Modul umgeschaltet - binde neu.")
                state["rebind"] = True
                server.should_exit = True

    threading.Thread(target=rebind_watch, daemon=True).start()

    use_tray = "--no-tray" not in sys.argv
    if use_tray:
        try:
            import pystray
            from ncommon.tray import make_icon_image
        except Exception:
            use_tray = False

    if not use_tray:
        serve_forever()
        return

    server_thread = threading.Thread(target=serve_forever, daemon=True)
    server_thread.start()

    def on_open(icon, item) -> None:
        open_ui()

    def on_quit(icon, item) -> None:
        state["quit"] = True
        launcher.close()
        if state["server"] is not None:
            state["server"].should_exit = True
        icon.stop()

    def watchdog() -> None:
        # Stirbt der Server (z.B. Port schon belegt), darf kein verwaistes
        # Tray-Symbol ohne laufenden Server übrig bleiben.
        server_thread.join()
        print("Server-Thread beendet - Tray-Symbol wird entfernt. "
              "Falls unerwartet: Läuft bereits eine andere Instanz auf dem Port?")
        launcher.close()
        try:
            icon.stop()
        except Exception:
            pass

    icon = pystray.Icon(
        "NightmareCatcher",
        make_icon_image(),
        f"NightmareCatcher ({url})",
        menu=pystray.Menu(
            pystray.MenuItem("Dashboard öffnen", on_open, default=True),
            pystray.MenuItem("Beenden", on_quit),
        ),
    )
    threading.Thread(target=watchdog, daemon=True).start()
    icon.run()  # blockiert bis "Beenden"
    server_thread.join(timeout=10)


if __name__ == "__main__":
    main()
