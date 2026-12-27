"""Bereitet das Statusbild des Messkerns (AgentCore.status) für das Fenster auf.

Reine Funktionen ohne Tk, damit sie ohne Bildschirm testbar sind. Jede
Funktion liefert Texte plus eine Stufe (ok | warning | error | muted), die das
Fenster auf die Token-Farben abbildet.
"""
from __future__ import annotations

import time
from typing import Optional

LEVEL_COLOR_KEY = {"ok": "ok", "warning": "warning", "critical": "error", "error": "error",
                   "unknown": "muted", "muted": "muted"}
TRIGGER_LABELS = {"anomaly": "Auffälligkeit", "command": "Auftrag", "manual": "Agent-Knopf"}
COMMAND_LABELS = {"traceroute": "Traceroute", "measure_now": "Sofort messen"}


def color_key(level: str) -> str:
    return LEVEL_COLOR_KEY.get(level, "muted")


def ago(ts: Optional[float], now: Optional[float] = None) -> str:
    if not ts:
        return "–"
    sec = max(0, int((now or time.time()) - ts))
    if sec < 60:
        return f"vor {sec} s"
    if sec < 3600:
        return f"vor {sec // 60} min"
    return f"vor {sec // 3600} h {sec % 3600 // 60} min"


def _fmt(value: Optional[float], unit: str, digits: int = 1) -> str:
    if value is None:
        return "–"
    return f"{value:.{digits}f} {unit}".replace(".", ",")


def chip(s: dict) -> tuple[str, str]:
    """Status-Chip oben rechts."""
    if not s.get("running"):
        return "Gestoppt", "muted"
    server = s.get("server")
    if server == "auth":
        return "Token abgelehnt", "error"
    if server == "offline":
        return "Server offline", "error"
    if server == "unknown":
        return "Startet …", "muted"
    if server == "duplicate":
        return "Server misst diesen PC", "warning"
    levels = [m.get("level") for m in s.get("measurements", [])]
    if "critical" in levels:
        return "Störung", "error"
    if "warning" in levels:
        return "Auffällig", "warning"
    return "Alles in Ordnung", "ok"


def server_lines(s: dict, now: Optional[float] = None) -> list[tuple[str, str, str]]:
    """(Beschriftung, Wert, Stufe) für die Karte 'Server'."""
    server = s.get("server")
    state = {
        "ok": ("verbunden", "ok"),
        "offline": ("nicht erreichbar", "error"),
        "auth": ("abgelehnt, bitte neu koppeln" if s.get("paired") else "Agent-Token abgelehnt", "error"),
        "duplicate": ("verbunden, Server misst diesen PC schon selbst", "warning"),
    }.get(server, ("noch keine Verbindung", "muted"))
    since = s.get("server_since")
    state_text = state[0] + (f" ({ago(since, now)})" if since and server != "ok" else "")
    rows = [
        ("Status", state_text, state[1]),
        ("Adresse", s.get("server_url") or "–", "muted"),
        ("Letzte Meldung", ago(s.get("last_report_ts"), now), "muted"),
    ]
    box = int(s.get("outbox") or 0)
    rows.append(("Zwischenspeicher", f"{box} Meldung(en)" if box else "leer", "warning" if box else "muted"))
    if s.get("paired"):
        rows.append(("Kopplung", "gekoppelt, Vorgaben vom Server", "muted"))
    else:
        rows.append(("Agent-Token", "gesetzt" if s.get("token_set") else "nicht gesetzt", "muted"))
    return rows


def signal_level(percent: Optional[int]) -> str:
    if percent is None:
        return "muted"
    if percent < 40:
        return "error"
    if percent < 60:
        return "warning"
    return "ok"


def wlan_view(s: dict) -> dict:
    """Karte 'Verbindung': Kopfzeile, Balken (Signal %) und Detailzeilen."""
    w = s.get("wlan")
    problem = s.get("wlan_problem")
    if not w:
        if problem == "location_permission":
            return {"title": "WLAN-Werte gesperrt", "bar": None, "level": "warning", "rows": [
                ("Hinweis", "Windows verlangt die Ortungsfreigabe für WLAN-Werte", "warning"),
                ("Abhilfe", "Einstellungen › Datenschutz › Ortung › Desktop-Apps erlauben", "muted")]}
        ctype = s.get("connection_type")
        if ctype:
            return {"title": "Kabel (LAN)", "bar": None, "level": "ok",
                    "rows": [("Verbindung", "kabelgebunden, keine WLAN-Werte", "muted")]}
        return {"title": "Noch keine Messung", "bar": None, "level": "muted", "rows": []}

    pct = w.get("wlan_signal_percent")
    rssi = w.get("rssi_dbm")
    rssi_txt = "–" if rssi is None else (("≈ " if w.get("rssi_estimated") else "") + f"{rssi} dBm")
    band = w.get("band")
    chan = w.get("wlan_channel")
    band_txt = " · ".join(x for x in (f"{band.replace('.', ',')} GHz" if band else "",
                                       f"Kanal {chan}" if chan else "") if x) or "–"
    tx, rx = w.get("tx_rate_mbps"), w.get("rx_rate_mbps")
    rate = _fmt(tx, "Mbit/s", 0) + ("" if rx is None or rx == tx else f" / ↓ {_fmt(rx, 'Mbit/s', 0)}")
    lvl = signal_level(pct)
    return {
        "title": f"WLAN {w.get('ssid') or ''}".strip(),
        "bar": pct, "level": lvl,
        "rows": [
            ("Signal", ("–" if pct is None else f"{pct} %") + f" · {rssi_txt}", lvl),
            ("Band", band_txt, "muted"),
            ("Rate", rate, "muted"),
            ("Access Point", w.get("bssid") or "–", "muted"),
        ],
    }


def target_rows(s: dict) -> list[dict]:
    rows = []
    for m in s.get("measurements", []):
        rows.append({
            "label": m.get("label", ""), "ip": m.get("ip", ""),
            "latency": _fmt(m.get("avg_latency_ms"), "ms"),
            "jitter": _fmt(m.get("jitter_ms"), "ms"),
            "loss": _fmt(m.get("loss_percent"), "%", 1),
            "level": color_key(m.get("level", "unknown")),
        })
    return rows


def activity_lines(s: dict, now: Optional[float] = None) -> list[tuple[str, str, str]]:
    """Karte 'Aufträge & Traceroute'."""
    rows = []
    tr = s.get("last_traceroute")
    running = int(s.get("traces_running") or 0)
    if running:
        rows.append(("Traceroute", f"{running} läuft …", "warning"))
    if tr:
        trig = TRIGGER_LABELS.get(tr.get("trigger"), tr.get("trigger") or "")
        text = f"{tr.get('target')}: {tr.get('summary')} ({trig}, {ago(tr.get('ts'), now)})"
        if not tr.get("sent"):
            text += ", zwischengespeichert"
        rows.append(("Letzte Traceroute", text, "ok" if tr.get("ok") else "warning"))
    elif not running:
        rows.append(("Letzte Traceroute", "noch keine", "muted"))
    cmd = s.get("last_command")
    if cmd:
        label = COMMAND_LABELS.get(cmd.get("kind"), str(cmd.get("kind")))
        rows.append(("Letzter Auftrag", f"#{cmd.get('id')} {label} ({ago(cmd.get('ts'), now)})", "muted"))
    rows.append(("Aufträge gesamt", str(s.get("commands_total") or 0), "muted"))
    return rows
