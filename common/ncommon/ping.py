"""Ping, TCP-Dienst-Check und Traceroute über die System-Kommandos.

Bewusst ohne Raw-Sockets, damit unter Windows keine Administratorrechte nötig
sind. Unter Windows öffnet sich dank CREATE_NO_WINDOW kein Konsolenfenster.
"""
from __future__ import annotations

import platform
import re
import socket
import statistics
import subprocess
import time
from typing import Optional, TypedDict

from ncommon.console import console_encoding

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_RTT_RE = re.compile(r"(?:zeit|time)[=<]([\d.]+)\s*ms", re.IGNORECASE)


class PingResult(TypedDict):
    sent: int
    received: int
    avg_latency_ms: Optional[float]
    jitter_ms: Optional[float]
    rtts: list[float]


def _safe_host(host) -> bool:
    """Defensiv: Ziele, die als Option gelesen würden ('-...') oder Leerzeichen enthalten,
    nie an ping/traceroute übergeben (die Einstellungen prüfen strenger, siehe ncommon.hosts)."""
    return isinstance(host, str) and bool(host) and not host.startswith("-") and not any(c.isspace() for c in host)


def _is_windows() -> bool:
    return platform.system().lower() == "windows"


def tcp_check(host: str, port: int, timeout_s: float = 2.0) -> Optional[float]:
    """TCP-Verbindungstest: Zeit in ms bis der Dienst auf host:port antwortet,
    None wenn nicht erreichbar. Prüft die Anwendung selbst, nicht nur das Gerät."""
    start = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout_s):
            return round((time.perf_counter() - start) * 1000, 1)
    except (OSError, ValueError):
        return None


def ping_once(ip: str, timeout_ms: int = 1000) -> Optional[float]:
    """Einzelner Ping; RTT in ms oder None bei Timeout/Fehler."""
    if not _safe_host(ip):
        return None
    if _is_windows():
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, timeout_ms // 1000)), ip]
    try:
        # Windows-Ausgabe kommt in der OEM-Codepage (deutsch: cp850).
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                              encoding=console_encoding(), timeout=timeout_ms / 1000 + 2, creationflags=NO_WINDOW)
    except Exception:
        return None
    m = _RTT_RE.search(proc.stdout)
    if m and proc.returncode == 0:
        return float(m.group(1))
    return None


def ping_host(ip: str, count: int = 8, timeout_ms: int = 1000) -> PingResult:
    """Mehrere Pings mit Verlust, Mittelwert und Jitter (Standardabweichung)."""
    if not _safe_host(ip):
        return {"sent": count, "received": 0, "avg_latency_ms": None, "jitter_ms": None, "rtts": []}
    windows = _is_windows()
    if windows:
        cmd = ["ping", "-n", str(count), "-w", str(timeout_ms), ip]
    else:
        cmd = ["ping", "-c", str(count), "-W", str(max(1, timeout_ms // 1000)), ip]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                              encoding=console_encoding(), timeout=count * (timeout_ms / 1000 + 1) + 5, creationflags=NO_WINDOW)
        text = proc.stdout
    except Exception:
        return {"sent": count, "received": 0, "avg_latency_ms": None, "jitter_ms": None, "rtts": []}

    rtts = [float(x) for x in _RTT_RE.findall(text)]
    if windows:
        m = re.search(r"(?:Gesendet|Sent)\s*=\s*(\d+),\s*(?:Empfangen|Received)\s*=\s*(\d+)", text, re.IGNORECASE)
    else:
        m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", text)
    sent, received = (int(m.group(1)), int(m.group(2))) if m else (count, len(rtts))
    if windows:
        # "Antwort von <eigene IP>: Zielhost nicht erreichbar" zählt Windows als
        # empfangen, liefert aber keine Zeit -> nur Antworten mit Zeit zählen.
        received = min(received, len(rtts))

    avg = round(statistics.mean(rtts), 2) if rtts else None
    if len(rtts) > 1:
        jitter = round(statistics.pstdev(rtts), 2)
    elif len(rtts) == 1:
        jitter = 0.0
    else:
        jitter = None
    return {"sent": sent, "received": received, "avg_latency_ms": avg, "jitter_ms": jitter, "rtts": rtts}


def traceroute(ip: str, max_hops: int = 15) -> str:
    """Rohausgabe von tracert/traceroute (Parsen übernimmt der Aufrufer)."""
    if not _safe_host(ip):
        return "Traceroute fehlgeschlagen: ungültiges Ziel"
    if _is_windows():
        cmd = ["tracert", "-d", "-h", str(max_hops), ip]
    else:
        cmd = ["traceroute", "-n", "-m", str(max_hops), ip]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=60,
                              encoding=console_encoding(), creationflags=NO_WINDOW)
        return proc.stdout
    except Exception as e:
        return f"Traceroute fehlgeschlagen: {e}"
