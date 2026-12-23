"""WLAN-Telemetrie über ``netsh wlan show interfaces`` (nur Windows).

Liest je Messung SSID, BSSID, Signal (%), RSSI (dBm), Kanal, Band,
Übertragungs- und Empfangsrate sowie die MAC-Adresse des WLAN-Adapters.
Die Ausgabe wird in der OEM-Codepage gelesen (ncommon.console); die Zeile
„Übertragungsrate“ wird auch mit verstümmeltem Umlaut erkannt.
Versteht deutsche und englische Windows-Ausgaben, ältere (``BSSID``) und neuere
(``AP BSSID``, ``Band``, ``Rssi``) Formate.

Fehlt die RSSI-Zeile (ältere Windows-Versionen), wird sie aus der
Signalqualität geschätzt (Windows-Abbildung: dBm = Signal/2 - 100) und als
geschätzt markiert.

Windows 11 24H2 verlangt für netsh-WLAN-Abfragen die Ortungsfreigabe. Fehlt
sie, liefert ``get_wlan_info`` None und ``last_problem()`` den Wert
``"location_permission"``, damit das Agent-Fenster einen Hinweis zeigen kann.
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import platform
import re
import subprocess
from typing import Optional, TypedDict

from ncommon.console import console_encoding

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PROBLEM_LOCATION = "location_permission"
PROBLEM_NO_ADAPTER = "no_adapter"


class WlanInfo(TypedDict):
    connection_type: str
    ssid: Optional[str]
    bssid: Optional[str]
    wlan_signal_percent: Optional[int]
    rssi_dbm: Optional[int]
    rssi_estimated: bool
    wlan_channel: Optional[int]
    band: Optional[str]
    tx_rate_mbps: Optional[float]
    rx_rate_mbps: Optional[float]
    radio_type: Optional[str]
    mac: Optional[str]


_LAST_PROBLEM: Optional[str] = None

_MAC = r"([0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})"
_FIELDS = {
    "name": re.compile(r"^\s*Name\s*:\s*(.+)$", re.M),
    "state": re.compile(r"^\s*(?:State|Status|Zustand)\s*:\s*(.+)$", re.M | re.I),
    "ssid": re.compile(r"^\s*SSID\s*:\s*(.*)$", re.M),
    "bssid": re.compile(r"^\s*(?:AP\s+)?BSSID\s*:\s*" + _MAC, re.M | re.I),
    "mac": re.compile(r"^\s*(?:Physical address|Physische Adresse)\s*:\s*" + _MAC, re.M | re.I),
    "signal": re.compile(r"^\s*Signal\s*:\s*(\d+)\s*%", re.M | re.I),
    "rssi": re.compile(r"^\s*RSSI\s*:\s*(-?\d+)", re.M | re.I),
    "channel": re.compile(r"^\s*(?:Channel|Kanal)\s*:\s*(\d+)", re.M | re.I),
    "band": re.compile(r"^\s*Band\s*:\s*([\d.,]+)\s*GHz", re.M | re.I),
    "radio": re.compile(r"^\s*(?:Radio type|Funktyp)\s*:\s*(.+)$", re.M | re.I),
    "tx": re.compile(r"^\s*(?:Transmit rate|\S?bertragungsrate|Uebertragungsrate|Senderate)\s*\((?:Mbps|MBit/s)\)\s*:\s*([\d.,]+)", re.M | re.I),
    "rx": re.compile(r"^\s*(?:Receive rate|Empfangsrate)\s*\((?:Mbps|MBit/s)\)\s*:\s*([\d.,]+)", re.M | re.I),
}
_LOCATION_RE = re.compile(r"location permission|location services|Standortberechtigung|Ortungsdienst|Standortdienst", re.I)


def last_problem() -> Optional[str]:
    """Grund, warum die letzte Abfrage keine WLAN-Werte lieferte (oder None)."""
    return _LAST_PROBLEM


def _is_connected(state: str) -> bool:
    s = state.strip().lower()
    # "disconnected"/"getrennt"/"nicht verbunden" dürfen nicht als verbunden gelten
    if "disconnect" in s or "nicht" in s or "getrennt" in s:
        return False
    return s.startswith("connected") or s.startswith("verbunden")


def _num(raw: str) -> Optional[float]:
    try:
        return float(raw.replace(",", "."))
    except (TypeError, ValueError):
        return None


def band_from_channel(channel: Optional[int]) -> Optional[str]:
    """Rückfall ohne Band-Zeile. 6 GHz lässt sich am Kanal allein nicht
    erkennen (Kanäle überschneiden sich), daher nur 2.4 und 5."""
    if channel is None:
        return None
    if 1 <= channel <= 14:
        return "2.4"
    if 32 <= channel <= 177:
        return "5"
    return None


def _band(raw: Optional[str], channel: Optional[int]) -> Optional[str]:
    if raw:
        val = _num(raw)
        if val is not None:
            if 2 <= val < 3:
                return "2.4"
            if 4.5 <= val < 5.9:
                return "5"
            if 5.9 <= val < 7.5:
                return "6"
    return band_from_channel(channel)


def estimate_rssi(signal_percent: Optional[int]) -> Optional[int]:
    if signal_percent is None:
        return None
    return int(round(max(-100, min(-50, signal_percent / 2 - 100))))


def _norm_mac(raw: Optional[str]) -> Optional[str]:
    return raw.replace("-", ":").lower() if raw else None


def _blocks(text: str) -> list[str]:
    """Teilt die Ausgabe in einen Block je Schnittstelle (jeder beginnt mit 'Name')."""
    starts = [m.start() for m in _FIELDS["name"].finditer(text)]
    if not starts:
        return [text]
    return [text[a:b] for a, b in zip(starts, starts[1:] + [len(text)])]


def parse_netsh(text: str) -> tuple[Optional[WlanInfo], Optional[str]]:
    """Wertet die netsh-Ausgabe aus. Liefert (WLAN-Werte oder None, Problem oder None).
    Bei mehreren Adaptern zählt der erste verbundene."""
    if _LOCATION_RE.search(text or ""):
        return None, PROBLEM_LOCATION
    if not text or not _FIELDS["state"].search(text):
        return None, PROBLEM_NO_ADAPTER

    for block in _blocks(text):
        state = _FIELDS["state"].search(block)
        if not state or not _is_connected(state.group(1)):
            continue

        def grab(key: str) -> Optional[str]:
            m = _FIELDS[key].search(block)
            return m.group(1).strip() if m else None

        signal = int(grab("signal")) if grab("signal") else None
        channel = int(grab("channel")) if grab("channel") else None
        rssi_raw = grab("rssi")
        rssi = int(rssi_raw) if rssi_raw else None
        estimated = False
        if rssi is not None and not (-120 <= rssi <= 0):
            rssi = None
        if rssi is None:
            rssi = estimate_rssi(signal)
            estimated = rssi is not None
        tx = _num(grab("tx")) if grab("tx") else None
        rx = _num(grab("rx")) if grab("rx") else None
        ssid = grab("ssid")
        return {
            "connection_type": "WLAN",
            "ssid": ssid or None,
            "bssid": _norm_mac(grab("bssid")),
            "wlan_signal_percent": signal,
            "rssi_dbm": rssi,
            "rssi_estimated": estimated,
            "wlan_channel": channel,
            "band": _band(grab("band"), channel),
            "tx_rate_mbps": tx,
            "rx_rate_mbps": rx,
            "radio_type": grab("radio"),
            "mac": _norm_mac(grab("mac")),
        }, None
    return None, None  # WLAN-Adapter vorhanden, aber nicht verbunden (z. B. am Kabel)


def get_wlan_info() -> Optional[WlanInfo]:
    """WLAN-Werte des verbundenen Adapters oder None (LAN, kein Adapter,
    kein Windows, fehlende Ortungsfreigabe; Grund in ``last_problem()``)."""
    global _LAST_PROBLEM
    if platform.system().lower() != "windows":
        _LAST_PROBLEM = None
        return None
    try:
        proc = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            # netsh schreibt in der OEM-Codepage (deutsch: cp850), nicht cp1252
            capture_output=True, text=True, errors="replace", encoding=console_encoding(), timeout=5,
            creationflags=NO_WINDOW,  # kein aufblitzendes Konsolenfenster in der EXE
        )
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except Exception:
        _LAST_PROBLEM = PROBLEM_NO_ADAPTER
        return None
    info, problem = parse_netsh(text)
    _LAST_PROBLEM = problem
    return info
