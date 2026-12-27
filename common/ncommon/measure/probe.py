"""Einzelmessung je Ziel, Bewertung und Report-Aufbau (ohne Übertragung).

Reine Funktionen, gemeinsam für den Agenten und die Messung im Server-Prozess.
Die Konfiguration hat die Form, die der Agent seit 2.0 benutzt:

    {"agent":   {"device_name", "floor", "ping_count", "report_interval_seconds", ...},
     "targets": {"gateway", "floor_switch", "internet": [...]},
     "anomaly": {"loss_percent_trigger", "jitter_ms_trigger", "traceroute_on_anomaly"}}
"""
from __future__ import annotations

import uuid
from typing import Callable, Optional

from ncommon.ping import ping_host
from ncommon.version import APP_VERSION

PingFn = Callable[..., dict]


def build_targets(cfg: dict) -> list[tuple[str, str]]:
    """(Bezeichnung, Ziel) in fester Reihenfolge: Gateway, Etagen-Switch, Internet-1..n."""
    t = cfg["targets"]
    targets = [("Gateway", t["gateway"])]
    if t.get("floor_switch"):
        targets.append(("Etagen-Switch", t["floor_switch"]))
    for i, ip in enumerate(t.get("internet") or []):
        targets.append((f"Internet-{i + 1}", ip))
    return targets


def local_mac() -> Optional[str]:
    """MAC des Haupt-Netzadapters (für LAN-PCs). None, wenn Python nur eine
    Zufallsadresse kennt (Multicast-Bit gesetzt)."""
    node = uuid.getnode()
    if (node >> 40) & 1:
        return None
    return ":".join(f"{(node >> s) & 0xff:02x}" for s in range(40, -1, -8))


def is_critical(loss: float, sent: int, received: int, thr: dict, prev_over: bool = False) -> bool:
    """Kritisch erst bei Totalausfall, bei mindestens zwei verlorenen Pings in
    einem Durchlauf oder im zweiten Durchlauf in Folge über der kritischen
    Schwelle. Ein einzelner verlorener Ping (1 von 8 = 12,5 %) ist höchstens
    eine Warnung."""
    if sent and received == 0:
        return True
    if loss < 2 * thr["loss_percent_trigger"]:
        return False
    return (sent - received) >= 2 or prev_over


def level(loss: float, jitter: float, received: int, thr: dict,
          sent: Optional[int] = None, prev_over: bool = False) -> str:
    """ok | warning | critical für die Statusanzeige."""
    if received == 0 or is_critical(loss, sent if sent is not None else received + 2,
                                    received, thr, prev_over):
        return "critical"
    if loss >= thr["loss_percent_trigger"] or jitter >= thr["jitter_ms_trigger"]:
        return "warning"
    return "ok"


def measure_target(label: str, ip: str, cfg: dict, prev_over: bool = False,
                   ping_fn: Optional[PingFn] = None) -> tuple[dict, Optional[dict]]:
    """Misst ein Ziel und liefert (Messwert, Ereignis oder None).

    ``prev_over``: lag der vorige Durchlauf zu diesem Ziel schon über der
    kritischen Verlustschwelle?"""
    a = cfg["agent"]
    thr = cfg["anomaly"]
    r = (ping_fn or ping_host)(ip, count=a.get("ping_count", 8))
    loss = 0.0 if r["sent"] == 0 else (1 - r["received"] / r["sent"]) * 100

    measurement = {
        "target_label": label, "target_ip": ip,
        "sent": r["sent"], "received": r["received"],
        "avg_latency_ms": r["avg_latency_ms"], "jitter_ms": r["jitter_ms"],
    }

    jitter = r["jitter_ms"] or 0
    loss_anomaly = loss >= thr["loss_percent_trigger"]
    jitter_anomaly = jitter >= thr["jitter_ms_trigger"]
    if not (loss_anomaly or jitter_anomaly):
        return measurement, None

    critical = is_critical(loss, r["sent"], r["received"], thr, prev_over)
    if r["received"] == 0:
        values = "keine Antwort"   # ohne Antwort gibt es weder Jitter noch Latenz
    else:
        values = f"Jitter {r['jitter_ms']} ms, Latenz {r['avg_latency_ms']} ms"
    event = {
        "severity": "critical" if critical else "warning",
        "category": "packet_loss" if loss_anomaly else "jitter",
        "message": f"Auffällig zu {label} ({ip}): {loss:.1f}% Verlust, {values}",
        "detail": {
            "target_label": label, "target_ip": ip,
            "loss_percent": round(loss, 1), "jitter_ms": r["jitter_ms"],
            "avg_latency_ms": r["avg_latency_ms"],
        },
    }
    return measurement, event


def build_payload(cfg: dict, ts: float, results: list[tuple[dict, Optional[dict]]],
                  wlan: Optional[dict], mac_fallback: Optional[str] = None,
                  device_id: Optional[str] = None) -> dict:
    """Report nach docs/api-v2.md (``ReportIn``); WLAN-Felder nur bei WLAN.
    ``device_id`` (feste Geräte-ID, ab 2.1) nur, wenn bekannt."""
    a = cfg["agent"]
    w = wlan or {}
    payload = {
        "device_name": a["device_name"],
        "floor": a["floor"],
        "ts": ts,
        "connection_type": w.get("connection_type") or "LAN",
        "wlan_signal_percent": w.get("wlan_signal_percent"),
        "wlan_channel": w.get("wlan_channel"),
        "rssi_dbm": w.get("rssi_dbm"),
        "band": w.get("band"),
        "bssid": w.get("bssid"),
        "tx_rate_mbps": w.get("tx_rate_mbps"),
        "mac": w.get("mac") or mac_fallback,
        "agent_version": APP_VERSION,
        "measurements": [m for m, _ in results],
        "events": [e for _, e in results if e is not None],
    }
    if device_id:
        payload["device_id"] = device_id
    return payload


def status_rows(results: list[tuple[dict, Optional[dict]]], thr: dict,
                prev: dict[str, bool]) -> list[dict]:
    """Zeilen für die Statusanzeige (Agent-Fenster, lokale Statusseite)."""
    rows = []
    for m, _ in results:
        loss = 0.0 if not m["sent"] else round((1 - m["received"] / m["sent"]) * 100, 1)
        rows.append({
            "label": m["target_label"], "ip": m["target_ip"], "loss_percent": loss,
            "avg_latency_ms": m["avg_latency_ms"], "jitter_ms": m["jitter_ms"],
            "level": level(loss, m["jitter_ms"] or 0, m["received"], thr,
                           sent=m["sent"], prev_over=prev.get(m["target_ip"], False)),
        })
    return rows
