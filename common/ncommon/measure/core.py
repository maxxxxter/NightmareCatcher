"""Mess-Schleife ohne Übertragungsweg: ``MeasureCore``.

Gemeinsamer Kern für den Agenten (meldet per HTTP an den Server) und die
Messung im Server-Prozess (speichert direkt in die eigene Datenbank). Der Kern
misst, bewertet, führt Traceroutes aus und arbeitet Aufträge ab; *wohin* das
Ergebnis geht, entscheiden fünf Methoden, die eine Unterklasse überschreibt:

``submit_report(payload) -> list[dict] | None``
    Report abliefern. Liefert die mitgegebenen Aufträge (evtl. leer) oder None,
    wenn nichts abgeliefert werden konnte.
``submit_traceroute(payload) -> (abgeliefert: bool, id: int | None)``
    Traceroute-Ergebnis abliefern.
``post_result(command_id, result) -> bool``
    Ergebnis eines Auftrags melden.
``fetch_commands() -> list[dict]``
    Offene Aufträge zwischen zwei Reports abholen (nur bei langen Intervallen).
``can_poll() -> bool``
    Darf ``fetch_commands`` gerade aufgerufen werden?

Alle öffentlichen Methoden sind thread-sicher. ``run()`` blockiert bis
``stop()``; danach ``close()`` aufrufen, damit laufende Traceroutes ihr
Ergebnis noch abliefern können.
"""
from __future__ import annotations

import collections
import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from typing import Callable, Optional

from ncommon.measure import probe, tracer, wlan as wlan_mod

ANOMALY_TRACE_COOLDOWN_S = 300   # höchstens eine Auffälligkeits-Traceroute je Ziel in 5 min
MAX_TRACE_QUEUE = 8              # laufende + wartende Traceroutes (je Ziel höchstens eine)
MAX_PENDING_MEASURE = 20         # gesammelte measure_now-Aufträge bis zur nächsten Messung
COMMAND_POLL_SECONDS = 5         # Zusatzabfrage der Aufträge bei langen Meldeintervallen
TRACE_MAX_HOPS = 20
CLOSE_WAIT_S = 5.0               # beim Stoppen so lange auf laufende Traceroutes warten

MeasureFn = Callable[[str, str, dict, bool], tuple]


class MeasureCore:
    """Messdurchläufe, Traceroutes, Aufträge und Statusbild (ohne Übertragung)."""

    #: Wort für das Protokoll nach erfolgreichem Abliefern ("übertragen", "gespeichert").
    delivered_word = "übertragen"

    def __init__(self, cfg: dict, targets: list[tuple[str, str]], log: Callable[[str], None] = print,
                 on_status: Optional[Callable[[dict], None]] = None,
                 trace_fn: Optional[Callable[[str], list]] = None,
                 wlan_fn: Optional[Callable[[], Optional[dict]]] = None,
                 mac_fn: Optional[Callable[[], Optional[str]]] = probe.local_mac,
                 trace_workers: int = 2,
                 wlan_problem_fn: Optional[Callable[[], Optional[str]]] = None,
                 measure_fn: Optional[MeasureFn] = None,
                 device_id: Optional[str] = None) -> None:
        self.cfg = cfg
        self.a = cfg["agent"]
        self.targets = targets
        self.log = log
        self.on_status = on_status
        self.device_id = device_id
        self.trace_fn = trace_fn or (lambda target: tracer.trace(target, max_hops=TRACE_MAX_HOPS))
        self.wlan_fn = wlan_fn or wlan_mod.get_wlan_info
        if wlan_problem_fn is None and self.wlan_fn is wlan_mod.get_wlan_info:
            wlan_problem_fn = wlan_mod.last_problem
        self.wlan_problem_fn = wlan_problem_fn
        self.measure_fn: MeasureFn = measure_fn or (
            lambda label, ip, c, prev_over: probe.measure_target(label, ip, c, prev_over))
        self._mac_fallback = mac_fn() if mac_fn else None

        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=trace_workers, thread_name_prefix="nc-trace")
        self._seen_commands: collections.deque = collections.deque(maxlen=500)
        self._pending_measure: list[int] = []
        self._tracing: set[str] = set()
        self._trace_futures: set = set()
        self._last_anomaly_trace: dict[str, float] = {}
        self._last_wlan_problem: Optional[str] = None
        self._over_crit: dict[str, bool] = {}  # Ziel -> voriger Durchlauf über kritischer Schwelle

        self.status: dict = {
            "running": False,
            "device_name": self.a.get("device_name"), "floor": self.a.get("floor"),
            "device_id": device_id,
            "last_cycle_ts": None,
            "connection_type": None,
            "wlan": None,
            "wlan_problem": None,
            "measurements": [],
            "events_last_cycle": 0,
            "traces_running": 0,
            "last_traceroute": None,
            "last_command": None,
            "commands_total": 0,
        }

    # ------------------------------------------------------- Übertragungsweg

    def submit_report(self, payload: dict) -> Optional[list[dict]]:  # pragma: no cover - abstrakt
        raise NotImplementedError

    def submit_traceroute(self, payload: dict) -> tuple[bool, Optional[int]]:  # pragma: no cover
        raise NotImplementedError

    def post_result(self, command_id: int, result: dict) -> bool:  # pragma: no cover
        raise NotImplementedError

    def fetch_commands(self) -> list[dict]:
        return []

    def can_poll(self) -> bool:
        return True

    # ------------------------------------------------------------------ Status

    def _set_status(self, **changes) -> None:
        with self._state_lock:
            self.status.update(changes)
            snapshot = copy.deepcopy(self.status)
        if self.on_status:
            try:
                self.on_status(snapshot)
            except Exception:
                pass

    def snapshot(self) -> dict:
        with self._state_lock:
            return copy.deepcopy(self.status)

    def _now(self) -> str:
        return time.strftime('%H:%M:%S')

    # ---------------------------------------------------------------- Messung

    def measure(self) -> tuple[dict, list[dict], Optional[str]]:
        """Misst alle Ziele gleichzeitig, WLAN nebenher. Liefert (Report, Statuszeilen,
        WLAN-Problem) und aktualisiert das Statusbild; liefert nichts ab."""
        ts = time.time()
        with ThreadPoolExecutor(max_workers=len(self.targets) + 1) as pool:
            wlan_future = pool.submit(self.wlan_fn)
            prev = dict(self._over_crit)
            results = list(pool.map(lambda t: self.measure_fn(t[0], t[1], self.cfg, prev.get(t[1], False)),
                                    self.targets))
            try:
                wlan = wlan_future.result()
            except Exception:
                wlan = None

        payload = probe.build_payload(self.cfg, ts, results, wlan, self._mac_fallback, self.device_id)
        problem = self.wlan_problem_fn() if wlan is None and self.wlan_problem_fn else None
        if problem == wlan_mod.PROBLEM_LOCATION:
            # WLAN-Adapter vorhanden, Werte aber gesperrt (Windows 11 24H2 ohne
            # Ortungsfreigabe): nicht als LAN melden, WLAN-Felder bleiben leer.
            payload["connection_type"] = "WLAN"
        if problem == wlan_mod.PROBLEM_LOCATION and self._last_wlan_problem != problem:
            self.log(f"[{self._now()}] WLAN-Werte gesperrt: Windows verlangt die Ortungsfreigabe "
                     "(Einstellungen > Datenschutz > Ortung, 'Desktop-Apps Zugriff erlauben').")
        self._last_wlan_problem = problem

        thr = self.cfg["anomaly"]
        rows = probe.status_rows(results, thr, prev)
        for m, _ in results:
            loss = 0.0 if not m["sent"] else (1 - m["received"] / m["sent"]) * 100
            self._over_crit[m["target_ip"]] = loss >= 2 * thr["loss_percent_trigger"]
        self._set_status(last_cycle_ts=ts, connection_type=payload["connection_type"],
                         wlan=dict(wlan) if wlan else None, wlan_problem=problem,
                         measurements=rows, events_last_cycle=len(payload["events"]))
        return payload, rows, problem

    def cycle(self) -> Optional[dict]:
        """Ein Messdurchlauf: messen, Report abliefern, Auffälligkeits-Traceroutes
        starten, gesammelte measure_now-Aufträge beantworten, neue Aufträge annehmen."""
        payload, rows, _ = self.measure()
        ts = payload["ts"]
        commands = self.submit_report(payload)
        delivered = commands is not None
        n = len(payload["events"])
        if delivered:
            self.log(f"[{self._now()}] Messung {self.delivered_word} ("
                     + ("OK" if not n else f"{n} Auffälligkeit(en) gemeldet") + ")")

        if self.cfg["anomaly"].get("traceroute_on_anomaly"):
            for ev in payload["events"]:
                d = ev.get("detail") or {}
                if str(d.get("target_label", "")).startswith("Internet"):
                    self.maybe_anomaly_trace(d.get("target_ip"))

        pending, self._pending_measure = self._pending_measure, []
        for cid in pending:
            self.post_result(cid, {"ok": delivered, "report_ts": ts,
                                   "events": n, "measurements": len(rows)})

        self._queue_commands(commands or [])
        return payload

    # --------------------------------------------------------------- Aufträge

    def _queue_commands(self, cmds: list[dict]) -> None:
        for c in cmds:
            try:
                self.handle_command(c)
            except Exception as e:
                self.log(f"[{self._now()}] Auftrag fehlerhaft: {e}")

    def default_trace_target(self) -> str:
        internet = [ip for label, ip in self.targets if label.startswith("Internet")]
        return internet[0] if internet else self.targets[0][1]

    def handle_command(self, cmd: dict) -> None:
        cid = cmd.get("id")
        if cid is None or cid in self._seen_commands:
            return
        self._seen_commands.append(cid)
        kind = cmd.get("kind")
        payload = cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {}
        self._set_status(commands_total=self.status["commands_total"] + 1,
                         last_command={"id": cid, "kind": kind, "ts": time.time(),
                                       "trigger": payload.get("trigger")})
        if kind == "traceroute":
            target = str(payload.get("target") or self.default_trace_target()).strip()
            if not tracer.is_valid_target(target):
                self.log(f"[{self._now()}] Traceroute-Auftrag #{cid} abgelehnt: ungültiges Ziel")
                self.post_result(cid, {"ok": False, "error": "Ungültiges Ziel"})
                return
            why = {"mark": "Marker", "anomaly": "Auffälligkeit"}.get(payload.get("trigger"), "Server")
            if self.start_trace(target, "command", command_id=cid) is None:
                self.log(f"[{self._now()}] Auftrag #{cid}: Traceroute zu {target} läuft bereits "
                         "oder Warteschlange voll - übersprungen")
                self.post_result(cid, {"ok": False, "error": "Traceroute läuft bereits oder Warteschlange voll"})
                return
            self.log(f"[{self._now()}] Auftrag #{cid}: Traceroute zu {target} ({why})")
        elif kind == "measure_now":
            if len(self._pending_measure) >= MAX_PENDING_MEASURE:
                self.post_result(cid, {"ok": False, "error": "Zu viele offene Messaufträge"})
                return
            self.log(f"[{self._now()}] Auftrag #{cid}: sofort messen")
            self._pending_measure.append(cid)
            self.wake.set()
        else:
            self.log(f"[{self._now()}] Unbekannter Auftrag #{cid} ({kind}) - abgelehnt")
            self.post_result(cid, {"ok": False, "error": f"Unbekannter Auftrag '{kind}'"})

    def poll_commands(self) -> None:
        """Zusatzabfrage zwischen zwei Reports (nur bei langen Intervallen)."""
        if not self.can_poll():
            return
        try:
            cmds = self.fetch_commands()
        except Exception:
            return
        self._queue_commands(cmds or [])

    # -------------------------------------------------------------- Traceroute

    def maybe_anomaly_trace(self, target: Optional[str]) -> bool:
        if not target or not tracer.is_valid_target(target):
            return False
        now = time.time()
        with self._state_lock:
            if target in self._tracing:
                return False
            if now - self._last_anomaly_trace.get(target, 0) < ANOMALY_TRACE_COOLDOWN_S:
                return False
            self._last_anomaly_trace[target] = now
        self.start_trace(target, "anomaly")
        return True

    def start_trace(self, target: str, trigger: str, command_id: Optional[int] = None):
        """Startet eine Traceroute im Hintergrund (blockiert die Messung nicht).
        Gibt None zurück (und startet nichts), wenn zum selben Ziel schon eine läuft
        oder wartet oder die Warteschlange voll ist."""
        with self._state_lock:
            if target in self._tracing or len(self._tracing) >= MAX_TRACE_QUEUE:
                return None
            try:
                fut = self._pool.submit(self._trace_job_safe, target, trigger, command_id)
            except RuntimeError:  # Pool schon beendet (Stopp)
                return None
            self._tracing.add(target)
            running = len(self._tracing)
        self._set_status(traces_running=running)
        with self._state_lock:
            self._trace_futures.add(fut)
        fut.add_done_callback(self._forget_future)
        return fut

    def _forget_future(self, fut) -> None:
        with self._state_lock:
            self._trace_futures.discard(fut)

    def _trace_job_safe(self, target: str, trigger: str, command_id: Optional[int]) -> Optional[int]:
        """Wie ``_trace_job``, aber Fehler (z. B. beim Beenden schon geschlossener
        Zwischenspeicher) landen im Protokoll statt still im Future."""
        try:
            return self._trace_job(target, trigger, command_id)
        except Exception as e:
            self.log(f"[{self._now()}] Traceroute zu {target} fehlgeschlagen: {type(e).__name__}: {e}")
            with self._state_lock:
                self._tracing.discard(target)
                running = len(self._tracing)
            self._set_status(traces_running=running)
            return None

    def _trace_job(self, target: str, trigger: str, command_id: Optional[int]) -> Optional[int]:
        started = time.time()
        error = None
        try:
            hops = list(self.trace_fn(target) or [])[:tracer.MAX_HOPS_LIMIT]
        except Exception as e:
            hops, error = [], str(e)
        payload = {"device_name": self.a["device_name"], "target": target, "trigger": trigger,
                   "ts": started, "hops": hops}
        if command_id is not None:
            payload["command_id"] = command_id
        if self.device_id:
            payload["device_id"] = self.device_id
        sent, tr_id = self.submit_traceroute(payload)
        summary = error or tracer.summarize(hops, target)
        self.log(f"[{self._now()}] Traceroute zu {target}: {summary}"
                 + ("" if sent else " (zwischengespeichert)"))
        with self._state_lock:
            self._tracing.discard(target)
            running = len(self._tracing)
        self._set_status(traces_running=running, last_traceroute={
            "ts": started, "target": target, "trigger": trigger, "hops": len(hops),
            "summary": summary, "ok": error is None and bool(hops), "id": tr_id,
            "sent": sent})
        return tr_id

    # ------------------------------------------------------------------ Ablauf

    def interval(self) -> float:
        return float(self.a.get("report_interval_seconds", 10))

    def wait_next(self, started: float, interval: float) -> None:
        """Wartet bis zum nächsten Durchlauf (Intervall ab Messbeginn). Ein
        'sofort messen' oder Stopp beendet das Warten vorzeitig; bei langen
        Intervallen werden zwischendurch Aufträge abgefragt."""
        poll_s = COMMAND_POLL_SECONDS
        deadline = started + max(0.5, interval)
        poll = interval > 2 * poll_s
        while not self.stop_event.is_set():
            remaining = deadline - time.time()
            if remaining <= 0:
                return
            step = min(remaining, poll_s) if poll else remaining
            if self.wake.wait(step):
                self.wake.clear()
                return
            if poll and not self.stop_event.is_set():
                self.poll_commands()

    def run(self) -> None:
        self._set_status(running=True)
        try:
            while not self.stop_event.is_set():
                started = time.time()
                try:
                    self.cycle()
                except Exception as e:  # ein Fehler darf die Schleife nicht beenden
                    self.log(f"[{self._now()}] Messdurchlauf fehlgeschlagen: {e}")
                # Takt je Durchlauf neu lesen: ein gekoppelter Agent übernimmt ihn vom Server (P13).
                self.wait_next(started, self.interval())
        finally:
            self._set_status(running=False, traces_running=0)

    def stop(self) -> None:
        self.stop_event.set()
        self.wake.set()

    def close(self, timeout: float = CLOSE_WAIT_S) -> bool:
        """Beendet den Traceroute-Pool: wartende Aufträge verfallen, laufende
        bekommen bis zu ``timeout`` Sekunden, um ihr Ergebnis noch abzuliefern.
        Erst danach dürfen Übertragungsweg und Zwischenspeicher geschlossen werden.
        Liefert False, wenn noch Traceroutes liefen."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        with self._state_lock:
            pending = [f for f in self._trace_futures if not f.done()]
        if not pending:
            return True
        _, not_done = wait_futures(pending, timeout=max(0.0, timeout))
        if not_done:
            self.log(f"[{self._now()}] Beenden: {len(not_done)} Traceroute(s) nach {timeout:.0f} s "
                     "noch nicht fertig - Ergebnis wird verworfen")
            return False
        return True
