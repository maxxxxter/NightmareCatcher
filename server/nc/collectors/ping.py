"""Dauerping des Servers (Gateway, Internet-Referenz) und Geräte-Wächter (Ping oder TCP).

Kategorien je Ziel (Feld ``categories`` in :func:`check_targets`):
- Gateway:  ``ping_timeout`` / ``ping_latency`` (Bereich lan),
- Internet: ``internet_ping_timeout`` / ``internet_ping_latency`` (Bereich internet),
- Wächter:  ``watch_timeout`` / ``watch_latency``.

Timeouts: ein einzelner zählt nicht, ab 2 in Folge warning, ab 3 in Folge critical.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from ncommon.ping import ping_once, tcp_check

from nc.core import state
from nc.core.events import emit
from nc.core.grading import grade
from nc.core.registry import register_loop
from nc.db import repo_ping
from nc.settings import store as settings

log = logging.getLogger("nc.collectors.ping")


def check_targets(s: dict) -> list[dict]:
    """Die zwei festen Ping-Ziele plus die frei konfigurierten Geräte-Wächter."""
    targets = [
        {"label": "Gateway", "host": s["ping_target_local"], "port": None,
         "warn": s["ping_local_warn_ms"], "crit": s["ping_local_crit_ms"],
         "monitor_key": "monitor_ping", "kind": "ping", "categories": ("ping_timeout", "ping_latency")},
        {"label": "Internet", "host": s["ping_target_internet"], "port": None,
         "warn": s["ping_internet_warn_ms"], "crit": s["ping_internet_crit_ms"],
         "monitor_key": "monitor_ping", "kind": "ping",
         "categories": ("internet_ping_timeout", "internet_ping_latency")},
    ]
    for t in (s.get("watch_targets") or []):
        if not isinstance(t, dict):
            continue
        host = str(t.get("host") or "").strip()
        if not host:
            continue
        port = t.get("port") or None
        try:
            port = int(port) if port else None
        except (TypeError, ValueError):
            port = None
        targets.append({
            "label": str(t.get("name") or host).strip()[:40], "host": host, "port": port,
            "warn": s["watch_warn_ms"], "crit": s["watch_crit_ms"],
            "monitor_key": "monitor_watch", "kind": "tcp" if port else "ping",
            "categories": ("watch_timeout", "watch_latency"),
        })
    return targets


# Einzelne Timeouts sind normal (ein verlorenes Paket). Erst ab WARN_TIMEOUTS in Folge gibt es
# eine Warnung, ab CRIT_TIMEOUTS in Folge ein kritisches Ereignis.
WARN_TIMEOUTS = 2
CRIT_TIMEOUTS = 3


def timeouts_in_row(label: str) -> int:
    """Aufeinanderfolgende Timeouts am Ende des Puffers (einschließlich des gerade gespeicherten)."""
    n = 0
    for x in reversed(state.ping_buffer(label).items()):
        if x["rtt"] is not None:
            break
        n += 1
    return n


def timeout_level(in_row: int) -> Optional[str]:
    if in_row >= CRIT_TIMEOUTS:
        return "critical"
    if in_row >= WARN_TIMEOUTS:
        return "warning"
    return None


def run_check(t: dict) -> Optional[float]:
    return tcp_check(t["host"], t["port"]) if t["kind"] == "tcp" else ping_once(t["host"])


def record(targets: list[dict], results: list[Optional[float]], s: dict, now: float) -> None:
    """Ergebnisse speichern und Ereignisse erzeugen (synchron, läuft im Thread)."""
    cooldown = s["event_cooldown_seconds"]
    for stale in set(state.ping_samples) - {t["label"] for t in targets}:
        state.ping_samples.pop(stale, None)  # entfernte Wächter nicht weiter anzeigen
    history: dict[str, Optional[float]] = {}
    for t, rtt in zip(targets, results):
        label, host, port = t["label"], t["host"], t["port"]
        target_desc = f"{host}:{port}" if port else host
        check_desc = "Dienst-Check" if t["kind"] == "tcp" else "Dauerping"
        state.ping_buffer(label).append({"ts": now, "rtt": rtt})
        history[label] = rtt
        if not s[t["monitor_key"]]:
            continue  # Messung läuft weiter, nur keine Ereignisse
        is_watch = t["monitor_key"] == "monitor_watch"
        device = label if is_watch else "Diagnose-Server"
        cat_timeout, cat_latency = t["categories"]
        if rtt is None:
            in_row = timeouts_in_row(label)
            level = timeout_level(in_row)
            if level:
                emit("server", level, cat_timeout,
                     f"{check_desc} zu {label} ({target_desc}): keine Antwort ({in_row}× in Folge)",
                     device_name=device, detail={"timeouts_in_row": in_row}, ts=now,
                     cooldown_key=("srvping", label, "timeout", level), cooldown=cooldown)
        else:
            level = grade(rtt, t["warn"], t["crit"])
            if level in ("warning", "critical"):
                emit("server", level, cat_latency,
                     f"{check_desc} zu {label} ({target_desc}): Latenzspitze {rtt:.0f} ms (Warnung ab {t['warn']} ms)",
                     device_name=device, detail={"rtt_ms": rtt}, ts=now,
                     cooldown_key=("srvping", label, "latency"), cooldown=cooldown)
    try:
        repo_ping.insert(now, history)
    except Exception as e:  # noqa: BLE001
        log.debug("Ping-Historie speichern fehlgeschlagen: %s", e)


@register_loop("server_ping")
async def server_ping_loop() -> None:
    while True:
        s = settings.get_all(mask_secrets=False)
        targets = check_targets(s)
        results = await asyncio.gather(*[asyncio.to_thread(run_check, t) for t in targets])
        await asyncio.to_thread(record, targets, list(results), s, time.time())
        await asyncio.sleep(max(1, s["server_ping_interval_seconds"]))
