"""Traceroute ausführen und in das Hop-Format des API-Vertrags wandeln.

Ergebnis je Hop (docs/api-v2.md, ``TracerouteHop``):
``{"hop": 1, "ip": "192.168.1.1", "host": None, "rtt_ms": [1.0, 0.9, None]}``
``rtt_ms`` enthält einen Wert je Versuch, None = Zeitüberschreitung.

Versteht ``tracert`` (Windows, deutsch und englisch) und ``traceroute``
(Linux/macOS). Ziele werden vor dem Aufruf geprüft, damit ein Auftrag vom
Server keine Kommandozeilen-Optionen einschleusen kann.
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import ipaddress
import platform
import re
import subprocess
from typing import Optional

from ncommon.console import console_encoding

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_HOPS_LIMIT = 64  # Obergrenze laut Vertrag

_TARGET_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-:]{0,252})$")
_IP_TOKEN_RE = re.compile(r"^\[?([0-9A-Fa-f:.]+)\]?$")
_WIN_PROBE_RE = re.compile(r"(<\s*1|\d+(?:[.,]\d+)?)\s*ms|\*")
_HOP_START_RE = re.compile(r"^\s*(\d{1,2})\s+(.*)$")
# "<1 ms" heißt: schneller als 1 ms. Als Wert dafür 0.5 ms.
LESS_THAN_ONE_MS = 0.5


def is_valid_target(target: str) -> bool:
    """Nur Hostnamen und IP-Adressen; nichts, was mit '-' beginnt."""
    if not isinstance(target, str) or not target or len(target) > 253:
        return False
    try:
        ipaddress.ip_address(target)
        return True
    except ValueError:
        pass
    return bool(_TARGET_RE.match(target)) and ".." not in target


def _as_ip(token: str) -> Optional[str]:
    m = _IP_TOKEN_RE.match(token.strip())
    if not m:
        return None
    try:
        return str(ipaddress.ip_address(m.group(1)))
    except ValueError:
        return None


def _parse_windows_line(n: int, rest: str) -> dict:
    rtts: list[Optional[float]] = []
    pos = 0
    # Die ersten (bis zu drei) Messfelder: "<1 ms", "12 ms" oder "*"
    while len(rtts) < 3:
        m = _WIN_PROBE_RE.match(rest, pos)
        if not m:
            break
        if m.group(0).strip() == "*":
            rtts.append(None)
        elif m.group(1).replace(" ", "").startswith("<"):
            rtts.append(LESS_THAN_ONE_MS)
        else:
            rtts.append(float(m.group(1).replace(",", ".")))
        pos = m.end()
        while pos < len(rest) and rest[pos] == " ":
            pos += 1
    tail = rest[pos:].strip()
    ip = host = None
    bracket = re.search(r"\[([0-9A-Fa-f:.]+)\]", tail)
    if bracket:  # "host.example [1.2.3.4]" (tracert ohne -d)
        ip = _as_ip(bracket.group(1))
        host = tail[:bracket.start()].strip() or None
    else:
        first = tail.split()[0] if tail.split() else ""
        ip = _as_ip(first.rstrip("."))
    return {"hop": n, "ip": ip, "host": host, "rtt_ms": rtts}


def _parse_unix_line(n: int, rest: str) -> dict:
    tokens = rest.split()
    rtts: list[Optional[float]] = []
    ip = host = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "*":
            rtts.append(None)
        elif i + 1 < len(tokens) and tokens[i + 1] == "ms":
            try:
                rtts.append(float(tok))
            except ValueError:
                pass
            i += 1
        elif tok.startswith("(") and tok.endswith(")"):  # "host (1.2.3.4)" ohne -n
            if ip is None:
                ip = _as_ip(tok[1:-1])
        else:
            cand = _as_ip(tok)
            if cand and ip is None:
                ip = cand
            elif cand is None and ip is None and host is None and not tok.startswith("!"):
                host = tok
        i += 1
    if ip is None:
        host = None
    return {"hop": n, "ip": ip, "host": host, "rtt_ms": rtts[:5]}


def parse_traceroute(text: str) -> list[dict]:
    """Wandelt die Rohausgabe in eine Hop-Liste (höchstens 64 Hops, aufsteigend)."""
    hops: dict[int, dict] = {}
    for line in (text or "").splitlines():
        m = _HOP_START_RE.match(line)
        if not m:
            continue
        n = int(m.group(1))
        rest = m.group(2)
        if not (1 <= n <= MAX_HOPS_LIMIT) or n in hops:
            continue
        if "ms" not in rest and "*" not in rest:
            continue  # z. B. Kopfzeilen wie "1 Hop" in Übersetzungen
        if re.match(r"^\s*(?:<\s*1|\d+(?:[.,]\d+)?)\s*ms|^\s*\*", rest):
            hop = _parse_windows_line(n, rest)
        else:
            hop = _parse_unix_line(n, rest)
        hops[n] = hop
    return [hops[k] for k in sorted(hops)]


def run_traceroute(target: str, max_hops: int = 20, timeout_s: float = 90.0) -> str:
    """Rohausgabe von tracert/traceroute. Wirft ValueError bei ungültigem Ziel."""
    if not is_valid_target(target):
        raise ValueError(f"Ungültiges Ziel: {target!r}")
    max_hops = max(1, min(int(max_hops), MAX_HOPS_LIMIT))
    if platform.system().lower() == "windows":
        cmd = ["tracert", "-d", "-h", str(max_hops), "-w", "1000", target]
    else:
        cmd = ["traceroute", "-n", "-m", str(max_hops), "-w", "1", target]
    # tracert schreibt in der OEM-Codepage (deutsch: cp850)
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                          encoding=console_encoding(), timeout=timeout_s, creationflags=NO_WINDOW)
    return proc.stdout or ""


def trace(target: str, max_hops: int = 20) -> list[dict]:
    """Führt eine Traceroute aus und liefert die Hops (leer bei Fehlern)."""
    return parse_traceroute(run_traceroute(target, max_hops=max_hops))


def summarize(hops: list[dict], target: str) -> str:
    """Kurztext fürs Protokoll, z. B. '7 Hops, Ziel erreicht, letzter Hop 14.2 ms'."""
    if not hops:
        return "keine Antwort"
    last = hops[-1]
    reached = last.get("ip") is not None and last.get("ip") == target
    valid = [r for r in last.get("rtt_ms", []) if r is not None]
    timeouts = sum(1 for h in hops if h.get("ip") is None)
    parts = [f"{len(hops)} Hops", "Ziel erreicht" if reached else "Ziel nicht erreicht"]
    if valid:
        parts.append(f"letzter Hop {min(valid):.1f} ms")
    if timeouts:
        parts.append(f"{timeouts} ohne Antwort")
    return ", ".join(parts)
