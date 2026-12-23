"""Lokale Attrappen für P5: HTTP-Empfänger (ntfy, Telegram, Gotify, Webhook) und MQTT-Broker.
Es geht keine Nachricht an fremde Dienste."""
import json
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeHttp:
    def __init__(self):
        self.requests: list[dict] = []
        self.status = 200
        self.body = b'{"ok": true}'
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = raw
                fake.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                      "json": data})
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(fake.body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def fake_http():
    f = FakeHttp()
    yield f
    f.close()


def _read_packet(conn):
    first = conn.recv(1)
    if not first:
        return None, b""
    mult, length = 1, 0
    while True:
        b = conn.recv(1)[0]
        length += (b & 0x7F) * mult
        mult *= 128
        if not b & 0x80:
            break
    body = b""
    while len(body) < length:
        body += conn.recv(length - len(body))
    return first[0], body


class FakeBroker:
    """Nimmt CONNECT an, antwortet mit CONNACK (rc einstellbar) und sammelt PUBLISH-Pakete."""

    def __init__(self):
        self.rc = 0
        self.connects: list[dict] = []
        self.messages: list[dict] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            while True:
                try:
                    ptype, body = _read_packet(conn)
                except (OSError, IndexError):
                    return
                if ptype is None:
                    return
                kind = ptype >> 4
                if kind == 1:  # CONNECT
                    pos = 2 + struct.unpack("!H", body[:2])[0]
                    level, flags = body[pos], body[pos + 1]
                    pos += 4
                    fields = []
                    while pos < len(body):
                        n = struct.unpack("!H", body[pos:pos + 2])[0]
                        fields.append(body[pos + 2:pos + 2 + n].decode())
                        pos += 2 + n
                    self.connects.append({"level": level, "flags": flags, "fields": fields})
                    conn.sendall(bytes([0x20, 2, 0, self.rc]))
                    if self.rc:
                        return
                elif kind == 3:  # PUBLISH QoS 0
                    n = struct.unpack("!H", body[:2])[0]
                    topic = body[2:2 + n].decode()
                    payload = body[2 + n:].decode()
                    self.messages.append({"topic": topic, "payload": payload, "retain": bool(ptype & 1)})
                elif kind == 14:  # DISCONNECT
                    return

    def by_topic(self, topic):
        return [m for m in self.messages if m["topic"] == topic]

    def close(self):
        self._stop = True
        self.sock.close()


@pytest.fixture()
def fake_broker():
    b = FakeBroker()
    yield b
    b.close()


@pytest.fixture()
def notify_db(nc_db):
    from nc.notify import dispatcher, mqtt
    dispatcher.reset()
    mqtt.reset()
    yield nc_db
    dispatcher.reset()
