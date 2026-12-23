"""Benachrichtigungs-Attrappen: zeichnen alles auf, schicken nichts weiter.

- ``HttpSink``: ein HTTP-Empfänger für ntfy (``POST /<pfad>/``), Gotify
  (``POST /gotify/message`` mit ``X-Gotify-Key``) und den generischen Webhook
  (``POST /hook``). Jede Anfrage landet in ``requests``.
- ``SmtpSink``: Mini-SMTP über Sockets (EHLO, AUTH PLAIN, MAIL, RCPT, DATA, QUIT);
  ``aiosmtpd`` ist im Container nicht installiert und wird nicht gebraucht.
- ``MqttSink``: Mini-Broker für MQTT 3.1.1 (CONNECT → CONNACK, PUBLISH QoS 0,
  DISCONNECT), wie ihn ``nc/notify/mqtt.py`` braucht.
"""
from __future__ import annotations

import base64
import json
import socket
import socketserver
import struct
import threading
import time
from email import message_from_bytes, policy

from ._http import BackgroundHTTPServer, Request, Response, json_response


class HttpSink:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.server = BackgroundHTTPServer(self.handle).start()
        self.url = self.server.url

    def handle(self, req: Request) -> Response:
        if req.path == "/_fake/requests":
            with self.lock:
                return json_response(200, self.requests)
        entry = {"ts": time.time(), "method": req.method, "path": req.path, "query": req.query,
                 "headers": req.headers, "json": req.json(), "body": req.body.decode("utf-8", "replace")}
        with self.lock:
            self.requests.append(entry)
        if req.path.startswith("/gotify/"):
            if req.headers.get("x-gotify-key") != "gotify-app-token":
                return json_response(401, {"error": "Unauthorized"})
            return json_response(200, {"id": len(self.requests), "appid": 1})
        return json_response(200, {"id": f"msg{len(self.requests)}", "event": "message"})

    def by_kind(self, kind: str) -> list[dict]:
        prefix = {"ntfy": "/ntfy", "gotify": "/gotify/message", "webhook": "/hook"}[kind]
        with self.lock:
            return [r for r in self.requests if r["path"].startswith(prefix)]

    def stop(self) -> None:
        self.server.stop()


class _SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        sink: SmtpSink = self.server.sink  # type: ignore[attr-defined]
        w = self.wfile

        def say(line: str) -> None:
            w.write((line + "\r\n").encode())
            w.flush()

        say("220 fake-smtp.local ESMTP Attrappe")
        mail_from, rcpts, auth = None, [], None
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            cmd = line.split(" ", 1)[0].upper()
            if cmd in ("EHLO", "HELO"):
                w.write(b"250-fake-smtp.local\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n")
                w.flush()
            elif cmd == "AUTH":
                parts = line.split()
                if len(parts) >= 3 and parts[1].upper() == "PLAIN":
                    try:
                        auth = base64.b64decode(parts[2]).split(b"\0")[1].decode()
                    except Exception:  # noqa: BLE001
                        auth = "?"
                    say("235 2.7.0 Authentication successful")
                else:
                    say("504 Nur AUTH PLAIN")
            elif cmd == "MAIL":
                mail_from = line.split(":", 1)[1].strip()
                rcpts = []
                say("250 OK")
            elif cmd == "RCPT":
                rcpts.append(line.split(":", 1)[1].strip())
                say("250 OK")
            elif cmd == "DATA":
                say("354 End data with <CR><LF>.<CR><LF>")
                data = b""
                while True:
                    chunk = self.rfile.readline()
                    if not chunk or chunk in (b".\r\n", b".\n"):
                        break
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                msg = message_from_bytes(data, policy=policy.default)
                with sink.lock:
                    sink.mails.append({"ts": time.time(), "from": mail_from, "to": rcpts, "auth_user": auth,
                                       "subject": str(msg["Subject"]), "body": msg.get_body(("plain",)).get_content()
                                       if msg.get_body(("plain",)) else ""})
                say("250 OK: queued")
            elif cmd == "RSET":
                mail_from, rcpts = None, []
                say("250 OK")
            elif cmd == "NOOP":
                say("250 OK")
            elif cmd == "QUIT":
                say("221 Bye")
                return
            elif cmd == "STARTTLS":
                say("454 TLS nicht verfügbar")
            else:
                say("502 Unbekannt")


class _TCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class SmtpSink:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.mails: list[dict] = []
        self.server = _TCPServer(("127.0.0.1", 0), _SmtpHandler)
        self.server.sink = self  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True, name="fake-smtp").start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _read_exact(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


class _MqttHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sink: MqttSink = self.server.sink  # type: ignore[attr-defined]
        sock = self.request
        sock.settimeout(15)
        try:
            while True:
                header = _read_exact(sock, 1)[0]
                mult, length = 1, 0
                while True:
                    b = _read_exact(sock, 1)[0]
                    length += (b & 0x7F) * mult
                    mult *= 128
                    if not b & 0x80:
                        break
                body = _read_exact(sock, length) if length else b""
                ptype = header >> 4
                if ptype == 1:      # CONNECT
                    with sink.lock:
                        sink.connects += 1
                    sock.sendall(b"\x20\x02\x00\x00")
                elif ptype == 3:    # PUBLISH (QoS 0)
                    tlen = struct.unpack("!H", body[:2])[0]
                    topic = body[2:2 + tlen].decode("utf-8")
                    payload = body[2 + tlen:].decode("utf-8", "replace")
                    with sink.lock:
                        sink.messages.append({"ts": time.time(), "topic": topic, "payload": payload,
                                              "retain": bool(header & 0x01)})
                elif ptype == 12:   # PINGREQ
                    sock.sendall(b"\xd0\x00")
                elif ptype == 14:   # DISCONNECT
                    return
        except (ConnectionError, OSError):
            return


class MqttSink:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.messages: list[dict] = []
        self.connects = 0
        self.server = _TCPServer(("127.0.0.1", 0), _MqttHandler)
        self.server.sink = self  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True, name="fake-mqtt").start()

    def topics(self) -> set[str]:
        with self.lock:
            return {m["topic"] for m in self.messages}

    def payloads(self, topic: str) -> list:
        with self.lock:
            out = []
            for m in self.messages:
                if m["topic"] == topic:
                    try:
                        out.append(json.loads(m["payload"]))
                    except ValueError:
                        out.append(m["payload"])
            return out

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
