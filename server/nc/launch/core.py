"""CoreRunner: der gemeinsame Kern beider Startadapter (P16).

Öffnet die DB, baut die App, bindet je Ausbaustufe an 127.0.0.1 oder die LAN-Adresse
und bindet neu, wenn der Schalter server_module_enabled umgelegt wird (P11). Der
Desktop-Adapter (Tray, Browser) und der Dienst-Adapter (Windows-Dienst) unterscheiden
sich nur darin, wie sie starten, stoppen und die Oberfläche öffnen.

    runner = CoreRunner(mode="service", data_dir=Path(...))
    runner.prepare()          # Config, DB, App, ui-key, runtime.json
    runner.serve()            # blockiert bis stop()
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from nc.launch import paths

log = logging.getLogger("nc.launch")

REBIND_CHECK_SECONDS = 2.0
LOG_ROTATE_BYTES = 5 * 1024 * 1024


def loopback_socket(host: str, port: int):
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


def redirect_output_to_log(data_dir: Path, fallback: bool = False) -> None:
    """Ohne Konsole (EXE mit --windowed, Windows-Dienst) gibt es kein stdout/stderr.
    Ausgaben landen dann in der Logdatei im Datenordner. Ist sie größer als 5 MB,
    wird sie beim Start zu .1 (eine Generation)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    path = Path(data_dir) / paths.LOG_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_ROTATE_BYTES:
            old = path.with_name(path.name + ".1")
            if old.exists():
                old.unlink()
            path.replace(old)
    except OSError:
        pass
    try:
        log_file = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        if not fallback:
            raise
        # Ordner nicht beschreibbar: Log im Nutzerprofil, notfalls verwerfen; nie am Log scheitern.
        alt = paths.user_log_dir() / paths.LOG_NAME
        try:
            alt.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(alt, "a", encoding="utf-8", buffering=1)
        except OSError:
            log_file = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = log_file


class CoreRunner:
    def __init__(self, mode: str, data_dir: Path, config_path: Optional[str] = None):
        self.mode = mode
        self.data_dir = Path(data_dir)
        self.config_path = config_path or os.environ.get("NETDIAG_CONFIG") \
            or str(self.data_dir / paths.CONFIG_NAME)
        self.cfg = None
        self.app = None
        self.port = None
        self._server = None
        self._rebind = False
        self._quit = threading.Event()
        self.started = threading.Event()   # gesetzt, sobald uvicorn das erste Mal lauscht
        self.failed: Optional[BaseException] = None
        self.finished = threading.Event()  # gesetzt, solange serve() nicht läuft (inkl. Lifespan-Ende)
        self.finished.set()

    # --- Vorbereitung ---------------------------------------------------------

    def prepare(self) -> None:
        from ncommon.version import APP_VERSION

        from nc import db
        from nc.core import runtime
        from nc.core.config import load_config
        from nc.launch import uikey
        from nc.settings import store

        self.data_dir.mkdir(parents=True, exist_ok=True)
        cfg = load_config(self.config_path)
        if self.mode == paths.MODE_SERVICE and not os.environ.get("NC_DATA_DIR"):
            # Der Dienst nutzt immer die DB in seinem Datenordner. Eine alte config.yaml
            # kann auf den früheren Desktop-Ordner zeigen, auf den das Dienstkonto keinen
            # Zugriff hat (der Umzug kopiert die DB von dort, siehe migrate.py).
            cfg.database.path = str(self.data_dir / paths.DB_NAME)
        else:
            cfg.database.path = str(paths.resolve_db_path(cfg.database.path, self.data_dir))
        self.cfg = cfg
        self.port = cfg.server.port

        # DB vor dem Binden öffnen: die Ausbaustufe (Server-Modul an/aus) steht in den Einstellungen.
        db.init(cfg.database.path)
        store.seed_from_bootstrap(cfg)

        key = uikey.ensure_key(self.data_dir)
        runtime.configure(self.mode, self.data_dir, uikey.key_hash(key))
        uikey.write_runtime(self.data_dir, self.port, self.mode, APP_VERSION)

        from nc.app import create_app
        self.app = create_app(cfg, init_db=False)

    @property
    def ui_base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"   # die eigene Oberfläche läuft immer über Loopback

    # --- Betrieb --------------------------------------------------------------

    def serve(self) -> None:
        """Bindet je nach Stufe und bindet neu, wenn sich server_module_enabled ändert.
        Blockiert bis stop() oder bis uvicorn aufgibt (z. B. Port belegt)."""
        import uvicorn

        from nc.core import capabilities, logfilter

        self.finished.clear()
        threading.Thread(target=self._rebind_watch, daemon=True, name="nc-rebind").start()
        try:
            while not self._quit.is_set():
                host = capabilities.desired_bind_host(self.cfg.server.host)
                uv_config = uvicorn.Config(self.app, host=host, port=self.port)
                # Erst nach uvicorn.Config (das richtet die Logger ein): Tokens nicht im Klartext loggen.
                logfilter.install()
                server = uvicorn.Server(uv_config)
                self._server, self._rebind = server, False
                sockets = [uv_config.bind_socket()]
                extra = loopback_socket(host, self.port)   # eigene Oberfläche bleibt über 127.0.0.1 erreichbar
                if extra is not None:
                    sockets.append(extra)
                capabilities.set_current_bind(host, self.port, self.cfg.server.host)
                print(f"NightmareCatcher ({self.mode}): "
                      f"{'Server-Modul an' if host != capabilities.LOOPBACK_BIND else 'nur dieser PC'}"
                      f" - gebunden an {host}:{self.port}{' und 127.0.0.1' if extra is not None else ''}",
                      flush=True)
                threading.Thread(target=self._mark_started, args=(server,), daemon=True).start()
                if self._quit.is_set():
                    break
                server.run(sockets=sockets)
                capabilities.set_current_bind(None)
                if not self._rebind:
                    break
        except BaseException as e:  # noqa: BLE001 - Port belegt o. Ä.: Adapter entscheidet
            self.failed = e
            raise
        finally:
            self._server = None
            self.finished.set()

    def wait_finished(self, timeout: float = 20.0) -> bool:
        """Wartet, bis serve() samt Lifespan-Aufräumen (Mess-Schleifen) beendet ist."""
        return self.finished.wait(timeout)

    def _mark_started(self, server) -> None:
        while not self._quit.is_set() and self._server is server:
            if server.started:
                self.started.set()
                return
            time.sleep(0.1)

    def _rebind_watch(self) -> None:
        from nc.core import capabilities
        while not self._quit.is_set():
            time.sleep(REBIND_CHECK_SECONDS)
            server = self._server
            if server is not None and server.started and capabilities.restart_required():
                print("Server-Modul umgeschaltet - binde neu.", flush=True)
                self._rebind = True
                server.should_exit = True

    def stop(self) -> None:
        self._quit.set()
        server = self._server
        if server is not None:
            server.should_exit = True

    def close(self) -> None:
        """Nach serve(): DB schließen, Laufzeitdatei entfernen (Übergabe an den Dienst)."""
        from nc import db
        from nc.launch import uikey
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass
        uikey.clear_runtime(self.data_dir)
