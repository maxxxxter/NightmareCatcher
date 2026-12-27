"""Hilfen der Gesamtprobe: echte Prozesse (Server, Agenten), sichere Umgebung, Warten.

Sicherheitsnetz „nichts geht an echte Dienste“:
- Alle Adressen in den Einstellungen zeigen auf Attrappen auf 127.0.0.1.
- ``ping``/``traceroute`` sind Attrappen (``fakes/bin``) vorne im PATH.
- ``HTTP(S)_PROXY`` zeigt für Kindprozesse auf einen geschlossenen lokalen Port,
  ``NO_PROXY`` nimmt nur 127.0.0.1/localhost aus. So scheitert z. B. der
  GitHub-Update-Check sofort, statt ins Netz zu gehen.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FAKES = Path(__file__).resolve().parent / "fakes"
FAKE_BIN = FAKES / "bin"
SCREENSHOT_DIR = Path(os.environ.get("NC_E2E_SCREENSHOTS", "/mnt/project-files/p10-gesamttest/"))

# Schalter (siehe Kopf von test_gesamtprobe.py):
#   NC_E2E nicht gesetzt: nur die schnelle Migrationsprobe (ca. 10 s) läuft mit,
#   NC_E2E=1: zusätzlich die volle Gesamtprobe (ca. 70 s, Screenshots),
#   NC_E2E=0: alles unter tests/e2e übersprungen.
E2E_MODE = os.environ.get("NC_E2E", "")
E2E_ENABLED = E2E_MODE != "0"
E2E_FULL = E2E_MODE == "1"


def pytest_configure(config):
    config.addinivalue_line("markers", "e2e: Probe mit echten Prozessen (aus mit NC_E2E=0)")
    config.addinivalue_line("markers", "e2e_full: lange Gesamtprobe (nur mit NC_E2E=1)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "e2e" in item.keywords and not E2E_ENABLED:
            item.add_marker(pytest.mark.skip(reason="Proben mit echten Prozessen abgeschaltet (NC_E2E=0)"))
        elif "e2e_full" in item.keywords and not E2E_FULL:
            item.add_marker(pytest.mark.skip(reason="Gesamtprobe dauert ca. 70 s: mit NC_E2E=1 einschalten"))


def free_port() -> int:
    from .fakes._http import free_port as fp
    return fp()


def safe_env(tmp: Path, extra: Optional[dict] = None) -> dict:
    env = dict(os.environ)
    for k in list(env):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            env.pop(k)
    dead = "http://127.0.0.1:9"
    env.update({
        "PATH": f"{FAKE_BIN}{os.pathsep}{env.get('PATH', '')}",
        "HTTP_PROXY": dead, "HTTPS_PROXY": dead, "ALL_PROXY": dead,
        "http_proxy": dead, "https_proxy": dead, "all_proxy": dead,
        "NO_PROXY": "127.0.0.1,localhost,::1", "no_proxy": "127.0.0.1,localhost,::1",
        "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "NC_FAKE_PING_FILE": str(tmp / "fake-ping.json"),
    })
    env.pop("NC_NO_LOOPS", None)
    env.pop("NETDIAG_CONFIG", None)
    if extra:
        env.update(extra)
    return env


class Proc:
    """Ein Kindprozess mit Logdatei; stop() beendet ihn sauber (SIGTERM, dann SIGKILL)."""

    def __init__(self, name: str, cmd: list[str], cwd: Path, env: dict, log_dir: Path):
        self.name = name
        self.log_path = log_dir / f"{name}.log"
        self._log = open(self.log_path, "wb")
        self.popen = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=self._log, stderr=subprocess.STDOUT,
                                      start_new_session=True)

    def alive(self) -> bool:
        return self.popen.poll() is None

    def log(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def stop(self, timeout: float = 10) -> None:
        if self.alive():
            try:
                os.killpg(self.popen.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.popen.wait(timeout)
            except subprocess.TimeoutExpired:
                os.killpg(self.popen.pid, signal.SIGKILL)
                self.popen.wait(5)
        self._log.close()


def wait_until(fn: Callable[[], object], timeout: float = 30, interval: float = 0.5, what: str = "",
               show: Optional[Callable[[], object]] = None) -> object:
    """Ruft fn bis zu timeout Sekunden auf, bis sie etwas Wahres liefert; gibt das zurück.
    show: liefert bei Zeitüberschreitung den Zustand für die Fehlermeldung."""
    deadline = time.time() + timeout
    last_exc: Optional[BaseException] = None
    while time.time() < deadline:
        try:
            value = fn()
            if value:
                return value
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, AssertionError) as e:
            last_exc = e
        time.sleep(interval)
    state = ""
    if show is not None:
        try:
            state = f" – Zustand: {show()!r}"[:3000]
        except Exception as e:  # noqa: BLE001
            state = f" – Zustand nicht lesbar: {e!r}"
    raise AssertionError(f"Zeitüberschreitung ({timeout:.0f} s) beim Warten auf {what or fn}"
                         + (f" – letzter Fehler: {last_exc!r}" if last_exc else "") + state)


def session_header_for_db(db_path: Path) -> dict:
    """Legt in der DB eines laufenden Servers eine lokale Sitzung an (wie es /session/start
    täte) und gibt den Header dafür zurück (P11, core.session)."""
    import hashlib
    import json
    import secrets
    import sqlite3
    secret = secrets.token_urlsafe(32)
    con = sqlite3.connect(str(db_path), timeout=10)
    try:
        row = con.execute("SELECT value FROM settings WHERE key = 'ui_session_hashes'").fetchone()
        entries = json.loads(row[0]) if row else []
        entries.append({"h": hashlib.sha256(secret.encode()).hexdigest(), "ts": time.time()})
        con.execute("INSERT INTO settings (key, value) VALUES ('ui_session_hashes', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(entries[-8:]),))
        con.commit()
    finally:
        con.close()
    return {"X-NC-Session": secret}


class Api:
    """Kleiner Client für den laufenden Server (lokal mit Sitzungs-Token = Admin erlaubt)."""

    def __init__(self, base: str, db_path: Optional[Path] = None):
        self.base = base
        headers = session_header_for_db(db_path) if db_path else {}
        self.http = httpx.Client(base_url=base, timeout=15, trust_env=False, headers=headers)

    def get(self, path: str, **kw) -> httpx.Response:
        return self.http.get(path, **kw)

    def json(self, path: str, **kw):
        r = self.http.get(path, **kw)
        assert r.status_code == 200, f"GET {path}: HTTP {r.status_code} {r.text[:300]}"
        return r.json()

    def post(self, path: str, **kw) -> httpx.Response:
        return self.http.post(path, **kw)

    def put(self, path: str, **kw) -> httpx.Response:
        return self.http.put(path, **kw)

    def close(self) -> None:
        self.http.close()


def start_new_server(tmp: Path, db_path: Path, port: int, log_dir: Path, name: str = "server",
                     host: str = "127.0.0.1", extra_env: Optional[dict] = None) -> Proc:
    """Neuer Server (server/run.py) als echter Prozess auf 127.0.0.1:port mit eigener DB.
    host = server.host aus config.yaml (LAN-Bindung mit Server-Modul; 0.0.0.0 wie ab Werk)."""
    cfg = tmp / f"{name}-config.yaml"
    cfg.write_text(yaml.safe_dump({"server": {"host": host, "port": port},
                                   "database": {"path": str(db_path)}}), encoding="utf-8")
    env = safe_env(tmp, {"NETDIAG_CONFIG": str(cfg), **(extra_env or {})})
    proc = Proc(name, [sys.executable, str(ROOT / "server" / "run.py"), "--no-browser", "--no-tray"],
                cwd=tmp, env=env, log_dir=log_dir)
    wait_for_http(f"http://127.0.0.1:{port}/api/ping", proc)
    return proc


def wait_for_http(url: str, proc: Proc, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not proc.alive():
            raise AssertionError(f"{proc.name} ist beendet:\n{proc.log()[-3000:]}")
        try:
            if httpx.get(url, timeout=2, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise AssertionError(f"{proc.name} antwortet nicht unter {url}:\n{proc.log()[-3000:]}")


def write_ping_file(tmp: Path, hosts: dict) -> None:
    path = tmp / "fake-ping.json"
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps({"hosts": hosts}), encoding="utf-8")
    tmp_path.replace(path)  # atomar, die Attrappe liest nie eine halbe Datei


def agent_config(path: Path, *, name: str, floor: str, server_url: str, gateway: str,
                 internet: list[str], floor_switch: str = "", interval: int = 3) -> Path:
    path.write_text(yaml.safe_dump({
        "agent": {"device_name": name, "floor": floor, "server_url": server_url,
                  "report_interval_seconds": interval, "ping_count": 4, "agent_token": ""},
        "targets": {"gateway": gateway, "floor_switch": floor_switch, "internet": internet},
        "anomaly": {"loss_percent_trigger": 2.0, "jitter_ms_trigger": 15, "traceroute_on_anomaly": True},
    }, allow_unicode=True), encoding="utf-8")
    return path


def start_agent(tmp: Path, log_dir: Path, cfg_path: Path, name: str, *, agent_dir: Path = ROOT / "agent",
                mac: Optional[str] = None, wlan: Optional[dict] = None, wrapper: bool = True) -> Proc:
    # Jeder Test-Agent bekommt eine eigene Geräte-ID: alle laufen auf demselben PC wie der
    # Server, der diesen PC selbst misst (sonst antwortet er "duplicate").
    env = safe_env(tmp, {"NC_DEVICE_ID": f"e2e-agent-{name}"})
    if wrapper:
        cmd = [sys.executable, str(FAKES / "run_agent.py"), "--agent-dir", str(agent_dir),
               "--outbox", str(tmp / f"{name}-outbox.db")]
        if mac:
            cmd += ["--mac", mac]
        if wlan:
            cmd += ["--wlan-json", json.dumps(wlan)]
        cmd.append(str(cfg_path))
    else:
        cmd = [sys.executable, str(agent_dir / "agent.py"), str(cfg_path)]
    return Proc(name, cmd, cwd=agent_dir, env=env, log_dir=log_dir)


V14_COMMIT = "c6131b27a28656ccabebe7b9ff91979384bf1c26"  # v1.4.0 auf main


def git_archive_v14(dest: Path) -> Path:
    """Holt den v1.4-Stand per git archive nach dest. Gibt dest zurück.

    Fest auf den v1.4.0-Commit gepinnt: nach dem Merge von 2.0 zeigt origin/main nicht mehr auf 1.4."""
    pytest.importorskip("uvicorn", reason="uvicorn fehlt (für den v1.4-Server nötig)")
    dest.mkdir(parents=True, exist_ok=True)
    ref = os.environ.get("NC_E2E_V14_REF", V14_COMMIT)
    ok = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], cwd=ROOT,
                        capture_output=True).returncode == 0
    if not ok:
        subprocess.run(["git", "fetch", "-q", "origin", ref], cwd=ROOT, capture_output=True, timeout=60)
    arch = subprocess.run(["git", "archive", ref, "server", "agent"], cwd=ROOT, capture_output=True, timeout=60)
    if arch.returncode != 0:
        pytest.skip(f"v1.4-Stand ({ref}) nicht verfügbar: {arch.stderr.decode()[:200]}")
    subprocess.run(["tar", "-x", "-C", str(dest)], input=arch.stdout, check=True)
    return dest


def node_playwright_available() -> bool:
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, timeout=30)
    return r.returncode == 0
