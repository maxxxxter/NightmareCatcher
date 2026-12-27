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
    """Messkern mit der eigenen Datenbank als Übertragungsweg.

    Holt Aufträge unter dem eigenen Gerätenamen und unter den Namen separater
    Agenten auf demselben PC ab (:func:`register_alias`), damit z. B. ein Marker im
    Agent-Fenster weiter eine Traceroute auslöst, obwohl der Agent selbst keine
    Aufträge mehr abholt."""

    delivered_word = "gespeichert"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.covered_since: Optional[float] = None   # Messbeginn des ersten gespeicherten Durchlaufs
        self.last_stored_ts: Optional[float] = None  # Zeitpunkt des letzten erfolgreich gespeicherten Reports
        self.last_store_ok = False                   # war der letzte Speicherversuch erfolgreich?
        self._cmd_owner: dict[int, str] = {}         # Auftrags-ID -> Gerätename, unter dem er angelegt war

    def _names(self) -> list[str]:
        own = self.a["device_name"]
        return [own] + [n for n in aliases() if n != own]

    def _pick(self) -> list[dict]:
        cmds: list[dict] = []
        for name in self._names():
            for row in repo_agent_commands.pick_pending(name):
                self._cmd_owner[row["id"]] = name
                cmds.append(row)
        if len(self._cmd_owner) > 1000:
            for cid in list(self._cmd_owner)[:500]:
                self._cmd_owner.pop(cid, None)
        return _commands(cmds)

    def submit_report(self, payload: dict) -> Optional[list[dict]]:
        if self.stop_event.is_set():
            return None  # nach dem Stopp nichts mehr speichern
        try:
            store_report(ReportIn.model_validate(payload), pick_commands=False)
        except Exception as e:  # noqa: BLE001 - DB gesperrt o. Ä.: Durchlauf gilt als nicht abgeliefert
            self.last_store_ok = False  # Lücke: Agent-Meldungen zählen wieder (owns_device)
            self.log(f"[{self._now()}] Messung konnte nicht gespeichert werden: {e}")
            return None
        self.last_store_ok = True
        self.last_stored_ts = time.time()
        if self.covered_since is None:
            self.covered_since = float(payload["ts"])
        return self._pick()

    def submit_traceroute(self, payload: dict) -> tuple[bool, Optional[int]]:
        cid = payload.get("command_id")
        owner = self._cmd_owner.get(cid) if cid is not None else None
        try:
            tr_id = store_traceroute(TracerouteIn.model_validate(payload))
        except Exception as e:  # noqa: BLE001
            self.log(f"[{self._now()}] Traceroute konnte nicht gespeichert werden: {e}")
            return False, None
        if owner and owner != self.a["device_name"]:
            repo_agent_commands.complete(cid, owner, {"traceroute_id": tr_id})
        return True, tr_id

    def post_result(self, command_id: int, result: dict) -> bool:
        try:
            return repo_agent_commands.complete(command_id, self._cmd_owner.get(command_id, self.a["device_name"]),
                                                result)
        except Exception:  # noqa: BLE001
            return False

    def fetch_commands(self) -> list[dict]:
        return [] if self.stop_event.is_set() else self._pick()


# ----------------------------------------------------------------- Zustand

ALIAS_TTL_S = 600   # Name eines separaten Agenten gilt so lange nach seinem letzten Report

_lock = threading.Lock()
_core: Optional[LocalMeasureCore] = None
_started_ts: Optional[float] = None
_aliases: dict[str, float] = {}
_log_lines: collections.deque = collections.deque(maxlen=LOG_LINES)


def _log(line: str) -> None:
    _log_lines.append(line)
    log.info("%s", line)


def current() -> Optional[LocalMeasureCore]:
    return _core


def register_alias(name: str) -> None:
    """Ein separater Agent auf diesem PC meldet sich unter ``name``: Aufträge an diesen
    Namen arbeitet ab jetzt die eigene Messung ab."""
    with _lock:
        _aliases[name] = time.time()


def aliases() -> list[str]:
    now = time.time()
    with _lock:
        for n in [n for n, ts in _aliases.items() if now - ts > ALIAS_TTL_S]:
            _aliases.pop(n, None)
        return list(_aliases)


def owns_device(device_id: Optional[str], ts: Optional[float] = None) -> bool:
    """Misst der Server den PC mit dieser Geräte-ID gerade selbst (und, mit ``ts``,
    auch schon zu diesem Zeitpunkt)?

    Nur, solange die eigene Messung eingeschaltet ist und tatsächlich läuft: hängt
    sie (kein Durchlauf seit drei Intervallen), werden Agenten-Meldungen wieder
    angenommen, damit der PC nicht aus der Statistik fällt. Ebenso, solange das
    Speichern der eigenen Messung zuletzt fehlschlug. Meldungen aus der Zeit
    vor dem ersten eigenen Durchlauf (z. B. nachgelieferte Meldungen aus einem
    Server-Ausfall) gelten nie als doppelt."""
    core = _core
    if core is None or not device_id or device_id != core.device_id:
        return False
    try:
        if not settings.get("local_measure_enabled"):
            return False
    except Exception:  # noqa: BLE001 - Einstellungen noch nicht bereit
        return False
    if not core.last_store_ok or core.last_stored_ts is None:
        return False
    stale_after = max(OWN_STALE_MIN_S, OWN_STALE_FACTOR * core.interval())
    if time.time() - core.last_stored_ts > stale_after:
        return False
    if ts is not None:
        covered = core.covered_since
        if covered is None or ts < covered - core.interval():
            return False
    return True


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


def _run(stop: threading.Event) -> None:
    """Mess-Schleife in einem eigenen Thread. Endet erst, wenn ``stop`` gesetzt ist,
    und räumt den Messkern selbst ab: so kann nach dem Ende nichts mehr messen oder
    speichern, auch wenn der Abbruch mitten in einem Durchlauf kam."""
    try:
        while not stop.is_set():
            try:
                s = settings.get_all(mask_secrets=False)
                if not s["local_measure_enabled"]:
                    if _core is not None:
                        _stop_core_sync()
                        _log(f"[{time.strftime('%H:%M:%S')}] Messung an diesem PC ausgeschaltet")
                    stop.wait(DISABLED_RECHECK_S)
                    continue
                core = _ensure_core(build_cfg(s))
                if stop.is_set():
                    break
                started = time.time()
                core.cycle()
                core.wait_next(started, core.interval())
            except Exception as e:  # noqa: BLE001 - ein Fehler darf die Schleife nicht beenden
                _log(f"[{time.strftime('%H:%M:%S')}] Messdurchlauf fehlgeschlagen: {type(e).__name__}: {e}")
                stop.wait(DISABLED_RECHECK_S)
    finally:
        _stop_core_sync()


JOIN_TIMEOUT_S = 30   # Ping-Durchlauf + Traceroute-Wartezeit beim Beenden


@register_loop("local_measure")
async def local_measure_loop() -> None:
    stop = threading.Event()
    worker = threading.Thread(target=_run, args=(stop,), name="nc-local-measure", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            await asyncio.sleep(1)
        raise RuntimeError("Mess-Thread unerwartet beendet")
    finally:
        # Abbruch beim Beenden: Thread stoppen (weckt auch das Warten) und auf ihn warten,
        # damit kein Messkern übrig bleibt, der nach dem Aufräumen weiter misst.
        stop.set()
        core = _core
        if core is not None:
            core.stop()
        await asyncio.to_thread(worker.join, JOIN_TIMEOUT_S)


def reset() -> None:
    """Nur für Tests."""
    _stop_core_sync()
    _log_lines.clear()
    with _lock:
        _aliases.clear()
