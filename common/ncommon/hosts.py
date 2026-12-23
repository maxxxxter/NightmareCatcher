"""Prüfung von Zielen für Ping und Traceroute (gemeinsam für Server und Agent).

Ziele landen als Argument in System-Kommandos (ping, tracert, traceroute).
Erlaubt sind nur IP-Adressen und Hostnamen; nichts, was mit '-' beginnt, damit
weder Einstellungen noch Aufträge Kommandozeilen-Optionen einschleusen können.
"""
from __future__ import annotations

import ipaddress
import re

_TARGET_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-:]{0,252})$")


def is_valid_target(target) -> bool:
    """True für IP-Adressen (v4/v6) und Hostnamen aus Buchstaben, Ziffern, '.', '-', ':'."""
    if not isinstance(target, str) or not target or len(target) > 253:
        return False
    try:
        ipaddress.ip_address(target)
        return True
    except ValueError:
        pass
    return bool(_TARGET_RE.match(target)) and ".." not in target
