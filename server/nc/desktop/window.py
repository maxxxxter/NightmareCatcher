"""Fenster-Prozess: die vorhandene Oberfläche in einem eigenen Fenster (P15).

Start: ``NightmareCatcher-Server.exe --window`` bzw. ``python run.py --window``,
nur vom ``UiLauncher`` aus. Protokoll (je Zeile ein JSON-Objekt bzw. Wort):

    stdin  1. Zeile  {"url": "http://127.0.0.1:8000/session/start?launch_token=…",
                      "title": "NightmareCatcher", "background": "#0b0f17"}
    stdin  danach    {"cmd": "show"}   Fenster nach vorn holen
                     {"cmd": "quit"}   Fenster schließen
                     Ende von stdin    Hauptprozess weg: Fenster schließen
    stdout           ready             Seite geladen
                     fail <grund>      kein Fenster möglich (Hauptprozess öffnet den Browser)

Das Start-Token kommt so nie auf die Kommandozeile. Die Web-Ansicht tauscht es wie
ein Browser über /session/start gegen das Sitzungs-Cookie; private_mode hält
Cookies nur im Speicher dieses Fensters.

Unter Windows nur mit WebView2 (Edge Chromium). Ohne WebView2-Laufzeit würde
pywebview still auf den alten Internet-Explorer-Renderer (mshtml) wechseln, den die
Oberfläche nicht kann; das Fenster bricht dann mit ``fail no_webview2`` ab.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from typing import IO, Optional

WIDTH, HEIGHT = 1280, 860
MIN_SIZE = (960, 600)
EXIT_OK, EXIT_FAIL = 0, 3


def _allowed_renderer(renderer: str) -> bool:
    if sys.platform == "win32":
        return renderer == "edgechromium"
    return True           # Linux/macOS (Entwicklung): GTK/Qt/Cocoa genügen


def _streams() -> tuple[IO[str], IO[str]]:
    # Gebaute EXE ohne Konsole: sys.stdin/stdout können None sein, die Pipes des
    # Hauptprozesses hängen aber an fd 0/1.
    inp = sys.stdin if sys.stdin is not None else os.fdopen(0, "r", encoding="utf-8")
    out = sys.stdout if sys.stdout is not None else os.fdopen(1, "w", encoding="utf-8")
    return inp, out


def main(stdin: Optional[IO[str]] = None, stdout: Optional[IO[str]] = None, webview_module=None) -> int:
    if stdin is None or stdout is None:
        s_in, s_out = _streams()
        stdin, stdout = stdin or s_in, stdout or s_out
    lock = threading.Lock()

    def emit(msg: str) -> None:
        with lock:
            try:
                stdout.write(msg + "\n")
                stdout.flush()
            except (OSError, ValueError):
                pass

    try:
        hello = json.loads(stdin.readline() or "{}")
        url = str(hello["url"])
    except (ValueError, KeyError, TypeError):
        emit("fail bad_handshake")
        return EXIT_FAIL
    if not url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
        emit("fail bad_url")       # nur die eigene Oberfläche, nie fremde Seiten
        return EXIT_FAIL

    webview = webview_module
    if webview is None:
        try:
            import webview  # type: ignore[no-redef]
        except Exception:  # noqa: BLE001 - pywebview fehlt oder pythonnet lädt nicht
            emit("fail no_pywebview")
            return EXIT_FAIL

    state = {"ready": False, "renderer": None}
    try:
        window = webview.create_window(
            str(hello.get("title") or "NightmareCatcher"), url,
            width=WIDTH, height=HEIGHT, min_size=MIN_SIZE,
            background_color=str(hello.get("background") or "#0b0f17"),
            text_select=True)
    except Exception as e:  # noqa: BLE001
        emit(f"fail create_window {type(e).__name__}")
        return EXIT_FAIL

    def on_initialized(renderer) -> bool:
        state["renderer"] = renderer
        if not _allowed_renderer(str(renderer)):
            emit("fail no_webview2")
            return False          # pywebview bricht das Öffnen ab
        return True

    def on_loaded() -> None:
        if not state["ready"]:
            state["ready"] = True
            emit("ready")

    window.events.initialized += on_initialized
    window.events.loaded += on_loaded

    def commands() -> None:
        for line in stdin:
            try:
                cmd = json.loads(line).get("cmd")
            except (ValueError, AttributeError):
                continue
            try:
                if cmd == "show":
                    window.restore()
                    window.show()
                elif cmd == "quit":
                    break
            except Exception:  # noqa: BLE001 - Fenster schon zu
                pass
        try:
            window.destroy()      # quit oder Hauptprozess beendet (stdin zu)
        except Exception:  # noqa: BLE001
            pass

    try:
        webview.start(commands, private_mode=True)
    except Exception as e:  # noqa: BLE001 - GUI startet nicht (z. B. kein Desktop)
        if not state["ready"]:
            emit(f"fail start {type(e).__name__}")
        return EXIT_FAIL
    if not state["ready"]:
        emit("fail closed_before_ready" if state["renderer"] else "fail no_gui")
        return EXIT_FAIL
    return EXIT_OK
