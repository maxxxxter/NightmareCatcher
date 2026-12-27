"""Start-Token für Tray und eigenes Fenster aus einem anderen Prozess (P16).

Der Kern hält Start-Tokens nur im eigenen Speicher (core.session). Läuft er als
Dienst, sitzen Tray-Symbol und Fenster in einem anderen Prozess (unter dem
angemeldeten Nutzer). Damit nur sie, nicht aber fremde Webseiten im Browser, eine
Sitzung bekommen, legt der Kern beim Start zwei Dateien in seinen Datenordner:

- ``ui-key``: zufälliges Geheimnis (32 Byte). Im Dienst-Datenordner dürfen es nur
  SYSTEM, Administratoren, das Dienstkonto und der einrichtende Nutzer lesen
  (Rechte setzt service_admin beim Einrichten). Eine Webseite kann keine Datei
  lesen; ein Programm, das als derselbe Nutzer läuft, könnte ohnehin das Cookie
  im Browser lesen.
- ``runtime.json``: Port, Prozess-ID, Startart, Version (kein Geheimnis).

Ein Client tauscht den Schlüssel gegen eine Start-Adresse:
``POST http://127.0.0.1:<port>/session/launch`` mit Header ``X-NC-UI-Key``, ohne
Origin-Header. Antwort ``{"launch_url": ".../session/start?launch_token=..."}``.
Die Adresse gilt einmal und 120 Sekunden (wie beim Desktop-Start).

``launch_url_from(data_dir)`` erledigt das in einem Aufruf (Tray-Client, P15-Fenster).
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Optional

KEY_FILE = "ui-key"
RUNTIME_FILE = "runtime.json"
HEADER = "X-NC-UI-Key"
LAUNCH_PATH = "/session/launch"


def key_hash(key: str) -> str:
    return hashlib.sha256(key.strip().encode("utf-8")).hexdigest()


def ensure_key(data_dir: Path) -> str:
    """Schlüssel lesen oder neu anlegen. Bleibt über Neustarts gleich, damit ein
    schon laufendes Tray-Symbol nach einem Dienst-Neustart weiter funktioniert."""
    path = Path(data_dir) / KEY_FILE
    try:
        key = path.read_text(encoding="ascii").strip()
        if len(key) >= 32:
            return key
    except (OSError, UnicodeDecodeError):
        pass
    key = secrets.token_urlsafe(32)
    tmp = path.with_suffix(".tmp")
    # 0o600 wirkt nur unter POSIX; unter Windows erbt die Datei die Ordnerrechte.
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(key)
    os.replace(tmp, path)
    return key


def write_runtime(data_dir: Path, port: int, mode: str, version: str) -> None:
    info = {"port": int(port), "pid": os.getpid(), "mode": mode, "version": version,
            "started": int(time.time())}
    path = Path(data_dir) / RUNTIME_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(info), encoding="utf-8")
    os.replace(tmp, path)


def clear_runtime(data_dir: Path) -> None:
    try:
        info = read_runtime(data_dir)
        if info and info.get("pid") == os.getpid():
            (Path(data_dir) / RUNTIME_FILE).unlink()
    except OSError:
        pass


def read_runtime(data_dir: Path) -> Optional[dict]:
    try:
        return json.loads((Path(data_dir) / RUNTIME_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_key(data_dir: Path) -> Optional[str]:
    try:
        key = (Path(data_dir) / KEY_FILE).read_text(encoding="ascii").strip()
        return key or None
    except (OSError, UnicodeDecodeError):
        return None


class LaunchError(RuntimeError):
    pass


def launch_url_from(data_dir: Path, timeout: float = 5.0, port: Optional[int] = None) -> str:
    """Start-Adresse vom laufenden Kern holen (Dienst oder anderer Desktop-Prozess)."""
    import httpx

    info = read_runtime(data_dir) or {}
    port = port or info.get("port")
    key = read_key(data_dir)
    if not port:
        raise LaunchError("NightmareCatcher läuft nicht (keine runtime.json).")
    if not key:
        raise LaunchError("Kein Zugriff auf den Schlüssel der Oberfläche (ui-key).")
    try:
        # trust_env=False: ein eingestellter Proxy darf 127.0.0.1 nicht umleiten.
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.post(f"http://127.0.0.1:{port}{LAUNCH_PATH}", headers={HEADER: key})
    except httpx.HTTPError as e:
        raise LaunchError(f"NightmareCatcher antwortet nicht auf Port {port}: {e}") from e
    if r.status_code != 200:
        raise LaunchError(f"Start-Adresse abgelehnt (HTTP {r.status_code}).")
    return r.json()["launch_url"]
