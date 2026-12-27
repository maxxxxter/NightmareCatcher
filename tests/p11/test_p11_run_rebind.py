"""P11: server/run.py bindet je Stufe und bindet beim Umschalten ohne Neustart neu (echter Prozess)."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))          # TEST-NET, es wird nichts gesendet
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _reachable(host, port):
    try:
        socket.create_connection((host, port), timeout=0.5).close()
        return True
    except OSError:
        return False


def _wait(fn, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.2)
    return False


def _session_header(db_path):
    """Lokale Sitzung direkt in der DB des laufenden Servers anlegen (wie /session/start)."""
    import hashlib
    import secrets
    import sqlite3
    secret = secrets.token_urlsafe(32)
    con = sqlite3.connect(str(db_path), timeout=10)
    try:
        con.execute("INSERT INTO settings (key, value) VALUES ('ui_session_hashes', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (json.dumps([{"h": hashlib.sha256(secret.encode()).hexdigest(), "ts": time.time()}]),))
        con.commit()
    finally:
        con.close()
    return {"X-NC-Session": secret}


LAN_IP = _lan_ip()


def _start(tmp_path, host, port, db_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"server": {"host": host, "port": port}, "database": {"path": str(db_path)}}))
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(NETDIAG_CONFIG=str(cfg), NC_NO_LOOPS="1", PYTHONUNBUFFERED="1")
    log = open(tmp_path / "server.log", "wb")
    proc = subprocess.Popen([sys.executable, str(ROOT / "server" / "run.py"), "--no-browser", "--no-tray"],
                            cwd=tmp_path, env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, log


@pytest.mark.skipif(LAN_IP is None, reason="keine Nicht-Loopback-Adresse verfügbar")
def test_specific_lan_host_keeps_loopback(tmp_path):
    """Codex-Review: server.host = konkrete LAN-Adresse -> Oberfläche über 127.0.0.1 bleibt erreichbar."""
    port = _free_port()
    db_path = tmp_path / "nc.db"
    # Bestands-DB vortäuschen ist aufwendig; stattdessen Stufe 2 über die API einschalten
    proc, log = _start(tmp_path, LAN_IP, port, db_path)
    try:
        assert _wait(lambda: _reachable("127.0.0.1", port)), (tmp_path / "server.log").read_text()
        headers = _session_header(db_path)
        r = httpx.put(f"http://127.0.0.1:{port}/api/v2/admin/settings", json={"server_module_enabled": True},
                      headers=headers, trust_env=False)
        assert r.status_code == 200, r.text
        assert _wait(lambda: _reachable(LAN_IP, port)), (tmp_path / "server.log").read_text()
        time.sleep(0.5)
        assert _reachable("127.0.0.1", port), (tmp_path / "server.log").read_text()
        caps = httpx.get(f"http://127.0.0.1:{port}/api/v2/meta/capabilities", trust_env=False).json()
        assert caps["stage"] == "server" and caps["bind"]["host"] == LAN_IP and caps["restart_required"] is False
        # Zurückschalten über eine offene Keepalive-Verbindung (Codex-Review: TIME_WAIT
        # auf dem zusätzlichen Loopback-Socket darf das Neubinden nicht verhindern)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, headers=headers) as keep:
            assert keep.get("/api/v2/overview").status_code == 200
            assert keep.put("/api/v2/admin/settings", json={"server_module_enabled": False}).status_code == 200
            assert _wait(lambda: not _reachable(LAN_IP, port)), (tmp_path / "server.log").read_text()
        time.sleep(1.0)
        assert proc.poll() is None, (tmp_path / "server.log").read_text()
        assert _wait(lambda: _reachable("127.0.0.1", port)), (tmp_path / "server.log").read_text()
        caps = httpx.get(f"http://127.0.0.1:{port}/api/v2/meta/capabilities", trust_env=False).json()
        assert caps["stage"] == "local" and caps["bind"]["host"] == "127.0.0.1"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()


@pytest.mark.skipif(LAN_IP is None, reason="keine Nicht-Loopback-Adresse verfügbar")
def test_run_binds_loopback_then_rebinds_to_lan(tmp_path):
    port = _free_port()
    db_path = tmp_path / "nc.db"
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"server": {"host": "0.0.0.0", "port": port}, "database": {"path": str(db_path)}}))
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(NETDIAG_CONFIG=str(cfg), NC_NO_LOOPS="1", PYTHONUNBUFFERED="1")
    log = open(tmp_path / "server.log", "wb")
    proc = subprocess.Popen([sys.executable, str(ROOT / "server" / "run.py"), "--no-browser", "--no-tray"],
                            cwd=tmp_path, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        assert _wait(lambda: _reachable("127.0.0.1", port)), (tmp_path / "server.log").read_text()
        assert not _reachable(LAN_IP, port)                       # Stufe 1: nur Loopback
        http = httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5)
        caps = http.get("/api/v2/meta/capabilities").json()
        assert caps["stage"] == "local" and caps["bind"]["host"] == "127.0.0.1"

        # Sitzung wie über /session/start anlegen (DB des laufenden Servers)
        headers = _session_header(db_path)
        r = http.put("/api/v2/admin/settings", json={"server_module_enabled": True}, headers=headers)
        assert r.status_code == 200, r.text
        assert _wait(lambda: _reachable(LAN_IP, port)), (tmp_path / "server.log").read_text()
        caps = httpx.get(f"http://127.0.0.1:{port}/api/v2/meta/capabilities", trust_env=False).json()
        assert caps["stage"] == "server" and caps["bind"]["host"] == "0.0.0.0" and caps["restart_required"] is False

        # Zurück auf Stufe 1: LAN wieder zu
        r = httpx.put(f"http://127.0.0.1:{port}/api/v2/admin/settings", json={"server_module_enabled": False},
                      headers=headers, trust_env=False)
        assert r.status_code == 200, r.text
        assert _wait(lambda: not _reachable(LAN_IP, port))
        assert _wait(lambda: _reachable("127.0.0.1", port))
        assert proc.poll() is None
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()
