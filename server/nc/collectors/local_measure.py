"""Messung an diesem PC im Server-Prozess (P12, Konzept 2.1).

Derselbe Messkern wie im Agenten (``ncommon.measure.core.MeasureCore``), aber
ohne HTTP: Reports und Traceroutes gehen direkt in die eigene Datenbank
(``nc.api.ingest.store_report`` / ``store_traceroute``), Aufträge (Marker,
"sofort messen", Traceroute von Hand) kommen direkt aus ``agent_commands``.
Läuft in Stufe 1 (lokal) und Stufe 2 (Server-Modul): Wird ein messender PC zum
Server, misst er weiter.

Der PC erscheint wie ein Agent unter seinem Gerätenamen (Einstellung
``local_device_name``, leer = Computername). Feste Geräte-ID siehe
``ncommon.measure.device_id``: Meldet ein separater Agent auf demselben PC,
antwortet ``POST /api/report`` mit ``status: "duplicate"`` und speichert nichts
(:func:`owns_device`).

Einstellungen: ``local_*`` (Gruppe "Messung an diesem PC"), Ziele aus
"Dauerping" (``ping_target_local``, ``ping_target_internet``), Schwellen aus
"Agenten" (``loss_percent_warn``, ``jitter_ms_warn``, ``traceroute_auto``).
Ändert sich eine davon, startet der Messkern mit den neuen Werten neu.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import socket
import threading
import time
from typing import Optional

from ncommon.hosts import is_valid_target
from ncommon.measure import device_id as device_id_mod
from ncommon.measure.core import MeasureCore

from nc.api.ingest import store_report, store_traceroute
from nc.api.models import ReportIn, TracerouteIn
from nc.core.registry import register_loop
from nc.db import repo_agent_commands
from nc.settings import store as settings

log = logging.getLogger("nc.collectors.local_measure")

DISABLED_RECHECK_S = 5      # ausgeschaltet: so oft nachsehen, ob wieder eingeschaltet
LOG_LINES = 50              # letzte Protokollzeilen für GET /api/v2/local/status
OWN_STALE_FACTOR = 3        # ohne Durchlauf seit 3 Intervallen gilt der PC nicht mehr als selbst gemessen
OWN_STALE_MIN_S = 60


def device_name(s: dict) -> str:
    name = str(s.get("local_device_name") or "").strip() or socket.gethostname().strip() or "Dieser PC"
    return name[:80]


def build_cfg(s: dict) -> dict:
    """Konfiguration für den Messkern aus den Server-Einstellungen."""
    internet: list[str] = []
    for host in (s.get("ping_target_internet"), s.get("local_internet_extra")):
        host = str(host or "").strip()
        if host and is_valid_target(host) and host not in internet:
            internet.append(host)
    floor_switch = str(s.get("local_floor_switch") or "").strip()
    return {
        "agent": {
            "device_name": device_name(s),
            "floor": str(s.get("local_floor") or "").strip()[:40],
            "report_interval_seconds": int(s["local_measure_interval_seconds"]),
            "ping_count": int(s["local_ping_count"]),
        },
        "targets": {
            "gateway": str(s["ping_target_local"]).strip(),
            "floor_switch": floor_switch if floor_switch and is_valid_target(floor_switch) else "",
            "internet": internet,
        },
        "anomaly": {
            "loss_percent_trigger": float(s["loss_percent_warn"]),
            "jitter_ms_trigger": float(s["jitter_ms_warn"]),
            "traceroute_on_anomaly": bool(s["traceroute_auto"]),
        },
    }


def _commands(rows: list[dict]) -> list[dict]:
    return [{"id": r["id"], "kind": r["kind"], "payload": r.get("payload") or {}} for r in rows]


class LocalMeasureCore(MeasureCore):
    """Messkern mit der eigenen Datenbank als Übertragungsweg."""

    delivered_word = "gespeichert"

    def submit_report(self, payload: dict) -> Optional[list[dict]]:
        try:
            return _commands(store_report(ReportIn.model_validate(payload)))
        except Exception as e:  # noqa: BLE001 - DB gesperrt o. Ä.: Durchlauf gilt als nicht abgeliefert
            self.log(f"[{self._now()}] Messung konnte nicht gespeichert werden: {e}")
            return None

    def submit_traceroute(self, payload: dict) -> tuple[bool, Optional[int]]:
        try:
            return True, store_traceroute(TracerouteIn.model_validate(payload))
        except Exception as e:  # noqa: BLE001
            self.log(f"[{self._now()}] Traceroute konnte nicht gespeichert werden: {e}")
            return False, None

    def post_result(self, command_id: int, result: dict) -> bool:
        try:
            return repo_agent_commands.complete(command_id, self.a["device_name"], result)
        except Exception:  # noqa: BLE001
            return False

    def fetch_commands(self) -> list[dict]:
        return _commands(repo_agent_commands.pick_pending(self.a["device_name"]))


# ----------------------------------------------------------------- Zustand

_lock = threading.Lock()
_core: Optional[LocalMeasureCore] = None
_started_ts: Optional[float] = None
_log_lines: collections.deque = collections.deque(maxlen=LOG_LINES)


def _log(line: str) -> None:
    _log_lines.append(line)
    log.info("%s", line)


def current() -> Optional[LocalMeasureCore]:
    return _core


def owns_device(device_id: Optional[str]) -> bool:
    """Misst der Server den PC mit dieser Geräte-ID gerade selbst?

    Nur, solange die eigene Messung eingeschaltet ist und tatsächlich läuft: hängt
    sie (kein Durchlauf seit drei Intervallen), werden Agenten-Meldungen wieder
    angenommen, damit der PC nicht aus der Statistik fällt."""
    core = _core
    if core is None or not device_id or device_id != core.device_id:
        return False
    try:
        if not settings.get("local_measure_enabled"):
            return False
    except Exception:  # noqa: BLE001 - Einstellungen noch nicht bereit
        return False
    last = core.status.get("last_cycle_ts") or _started_ts or 0
    stale_after = max(OWN_STALE_MIN_S, OWN_STALE_FACTOR * core.interval())
    return time.time() - last <= stale_after


def status() -> dict:
    """Zustand für GET /api/v2/local/status."""
    s = settings.get_all(mask_secrets=False)
    core = _core
    snap = core.snapshot() if core else {}
    return {
        "enabled": bool(s["local_measure_enabled"]),
        "running": core is not None,
        "device_id": core.device_id if core else device_id_mod.device_id(),
        "device_name": snap.get("device_name") or device_name(s),
        "floor": snap.get("floor", str(s.get("local_floor") or "")),
        "interval_seconds": int(s["local_measure_interval_seconds"]),
        "targets": [{"label": label, "target": host} for label, host in core.targets] if core else [],
        "last_cycle_ts": snap.get("last_cycle_ts"),
        "connection_type": snap.get("connection_type"),
        "wlan": snap.get("wlan"),
        "wlan_problem": snap.get("wlan_problem"),
        "measurements": snap.get("measurements", []),
        "events_last_cycle": snap.get("events_last_cycle", 0),
        "traces_running": snap.get("traces_running", 0),
        "last_traceroute": snap.get("last_traceroute"),
        "last_command": snap.get("last_command"),
        "log": list(_log_lines),
    }


def _make_core(cfg: dict) -> LocalMeasureCore:
    from ncommon.measure import probe
    targets = probe.build_targets(cfg)
    return LocalMeasureCore(cfg, targets, log=_log, device_id=device_id_mod.device_id())


def _stop_core_sync() -> None:
    global _core, _started_ts
    with _lock:
        core, _core, _started_ts = _core, None, None
    if core is not None:
        core.stop()
        core.close()
        core._set_status(running=False)


async def _stop_core() -> None:
    if _core is not None:
        await asyncio.to_thread(_stop_core_sync)


def _ensure_core(cfg: dict) -> LocalMeasureCore:
    global _core, _started_ts
    with _lock:
        if _core is not None and _core.cfg == cfg:
            return _core
    _stop_core_sync()
    core = _make_core(cfg)
    core._set_status(running=True)
    with _lock:
        _core, _started_ts = core, time.time()
    t = cfg["targets"]
    _log(f"[{time.strftime('%H:%M:%S')}] Messung an diesem PC gestartet: '{cfg['agent']['device_name']}', "
         f"Ziele {', '.join(label for label, _ in core.targets)}"
         + (" (ohne Etagen-Switch)" if not t["floor_switch"] else ""))
    return core


@register_loop("local_measure")
async def local_measure_loop() -> None:
    try:
        while True:
            s = settings.get_all(mask_secrets=False)
            if not s["local_measure_enabled"]:
                if _core is not None:
                    await _stop_core()
                    _log(f"[{time.strftime('%H:%M:%S')}] Messung an diesem PC ausgeschaltet")
                await asyncio.sleep(DISABLED_RECHECK_S)
                continue
            core = await asyncio.to_thread(_ensure_core, build_cfg(s))
            started = time.time()
            await asyncio.to_thread(core.cycle)
            await asyncio.to_thread(core.wait_next, started, core.interval())
    finally:
        # Abbruch beim Beenden: wartende Traceroutes verfallen, laufende bekommen bis zu 5 s.
        _stop_core_sync()


def reset() -> None:
    """Nur für Tests."""
    _stop_core_sync()
    _log_lines.clear()
