"""Gemeinsame Bausteine der Attrappen: HTTP-Server im Hintergrund-Thread, freie Ports."""
from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Request:
    """Was ein Handler über die Anfrage wissen muss (unabhängig von http.server)."""

    def __init__(self, method: str, path: str, query: dict, headers: dict, body: bytes):
        self.method = method
        self.path = path
        self.query = query
        self.headers = headers          # Schlüssel klein geschrieben
        self.body = body

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8") or "null")
        except ValueError:
            return None


# Antwort: (status, headers, body-bytes)
Response = tuple[int, dict, bytes]
Handler = Callable[[Request], Response]


def json_response(status: int, data, headers: Optional[dict] = None) -> Response:
    return status, {"Content-Type": "application/json", **(headers or {})}, json.dumps(data).encode("utf-8")


def text_response(status: int, text: str, ctype: str = "text/plain; charset=utf-8") -> Response:
    return status, {"Content-Type": ctype}, text.encode("utf-8")


class BackgroundHTTPServer:
    """ThreadingHTTPServer auf 127.0.0.1 mit einer einzigen Handler-Funktion."""

    def __init__(self, handler: Handler, port: int = 0, host: str = "127.0.0.1"):
        outer = handler

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # still
                pass

            def _handle(self):
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                req = Request(self.command, parts.path, {k: v[-1] for k, v in parse_qs(parts.query).items()},
                              {k.lower(): v for k, v in self.headers.items()}, body)
                try:
                    status, headers, payload = outer(req)
                except Exception as e:  # noqa: BLE001 - Attrappe soll nicht abstürzen
                    status, headers, payload = json_response(500, {"error": repr(e)})
                self.send_response(status)
                for k, v in headers.items():
                    if isinstance(v, (list, tuple)):
                        for item in v:
                            self.send_header(k, item)
                    else:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _handle

        self.httpd = ThreadingHTTPServer((host, port), _H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://{host}:{self.port}"
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "BackgroundHTTPServer":
        self._thread = threading.Thread(target=self.httpd.serve_forever, name=f"fake:{self.port}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
