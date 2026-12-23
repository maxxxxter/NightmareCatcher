"""NightmareCatcher-Agent 2.0: Messkern ohne Oberfläche.

Läuft auf jedem PC/Notebook, misst regelmäßig Ping/Jitter/Paketverlust zu
Gateway, Etagen-Switch und Internet-Zielen und meldet alles an den zentralen
Server. Neu in 2.0:

- **WLAN-Telemetrie (F1):** je Messung RSSI, Signal %, Kanal, Band, BSSID und
  Übertragungsrate aus ``netsh wlan show interfaces`` (wlan_utils.py).
- **Traceroute (F2):** bei Auffälligkeiten zu Internet-Zielen (mit Sperrzeit je
  Ziel) und auf Auftrag des Servers; das Ergebnis geht als Hop-Liste an
  ``POST /api/v2/traceroute`` (tracer.py).
- **Befehlskanal (F3):** Der Agent baut nie eine eingehende Verbindung auf.
  Aufträge (``traceroute``, ``measure_now``) kommen in der Antwort auf jeden
  Report; bei langen Meldeintervallen fragt er zusätzlich alle 5 s
  ``GET /api/v2/agent/commands`` ab.
- **Agent-Token:** ist eines eingestellt, geht es als ``X-Agent-Token`` mit.

Alle Ziele werden gleichzeitig gemessen, damit jedes Ziel lückenlos beobachtet
wird. Ist der Server nicht erreichbar, werden Reports und Traceroutes
zwischengespeichert (outbox.py) und später nachgeliefert, samt einem Ereignis
zum Ausfall.

Nutzung ohne Fenster:
    python agent.py              (Einstellungen aus agent.db)
    python agent.py config.yaml  (alte YAML-Konfiguration)
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import collections
import copy
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from pathlib import Path
from typing import Callable, Optional

import httpx
import yaml

import tracer
import wlan_utils
from ncommon.ping import ping_host
from ncommon.version import APP_VERSION
from outbox import REPORT_PATH, Outbox
from wlan_utils import get_wlan_info

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).parent  # neben der EXE
else:
    BASE_DIR = Path(__file__).parent
OUTBOX_PATH = BASE_DIR / "agent-outbox.db"

TRACEROUTE_PATH = "/api/v2/traceroute"
COMMANDS_PATH = "/api/v2/agent/commands"
MARK_PATH = "/api/v2/mark"
MARK_V1_PATH = "/api/mark"

ANOMALY_TRACE_COOLDOWN_S = 300   # höchstens eine Auffälligkeits-Traceroute je Ziel in 5 min
MAX_TRACE_QUEUE = 8              # laufende + wartende Traceroutes (je Ziel höchstens eine)
MAX_PENDING_MEASURE = 20         # gesammelte measure_now-Aufträge bis zur nächsten Messung
COMMAND_POLL_SECONDS = 5         # Zusatzabfrage der Aufträge bei langen Meldeintervallen
TRACE_MAX_HOPS = 20
CLOSE_WAIT_S = 5.0               # beim Stoppen so lange auf laufende Traceroutes warten


class AuthError(Exception):
    """Server verlangt ein (anderes) Agent-Token (HTTP 401/403)."""


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_targets(cfg: dict) -> list[tuple[str, str]]:
    targets = [("Gateway", cfg["targets"]["gateway"])]
    floor_switch = cfg["targets"].get("floor_switch")
    if floor_switch:
        targets.append(("Etagen-Switch", floor_switch))
    for i, ip in enumerate(cfg["targets"].get("internet", [])):
        targets.append((f"Internet-{i + 1}", ip))
    return targets


def auth_headers(cfg: dict) -> dict:
    token = str(cfg.get("agent", {}).get("agent_token") or "").strip()
    return {"X-Agent-Token": token} if token else {}


def local_mac() -> Optional[str]:
    """MAC des Haupt-Netzadapters (für LAN-PCs). None, wenn Python nur eine
    Zufallsadresse kennt (Multicast-Bit gesetzt)."""
    node = uuid.getnode()
    if (node >> 40) & 1:
        return None
    return ":".join(f"{(node >> s) & 0xff:02x}" for s in range(40, -1, -8))


def _is_critical(loss: float, sent: int, received: int, thr: dict, prev_over: bool = False) -> bool:
    """Kritisch erst bei Totalausfall, bei mindestens zwei verlorenen Pings in
    einem Durchlauf oder im zweiten Durchlauf in Folge über der kritischen
    Schwelle. Ein einzelner verlorener Ping (1 von 8 = 12,5 %) ist höchstens
    eine Warnung."""
    if sent and received == 0:
        return True
    if loss < 2 * thr["loss_percent_trigger"]:
        return False
    return (sent - received) >= 2 or prev_over


def _level(loss: float, jitter: float, received: int, thr: dict,
           sent: Optional[int] = None, prev_over: bool = False) -> str:
    if received == 0 or _is_critical(loss, sent if sent is not None else received + 2,
                                     received, thr, prev_over):
        return "critical"
    if loss >= thr["loss_percent_trigger"] or jitter >= thr["jitter_ms_trigger"]:
        return "warning"
    return "ok"


def _measure(label: str, ip: str, cfg: dict, prev_over: bool = False) -> tuple[dict, Optional[dict]]:
    """Misst ein Ziel und liefert (Messwert, Ereignis oder None).

    ``prev_over``: lag der vorige Durchlauf zu diesem Ziel schon über der
    kritischen Verlustschwelle?"""
    a = cfg["agent"]
    thr = cfg["anomaly"]
    r = ping_host(ip, count=a.get("ping_count", 8))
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

    critical = _is_critical(loss, r["sent"], r["received"], thr, prev_over)
    severity = "critical" if critical else "warning"
    if r["received"] == 0:
        values = "keine Antwort"   # ohne Antwort gibt es weder Jitter noch Latenz
    else:
        values = f"Jitter {r['jitter_ms']} ms, Latenz {r['avg_latency_ms']} ms"
    event = {
        "severity": severity,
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
                  wlan: Optional[dict], mac_fallback: Optional[str] = None) -> dict:
    """Report nach docs/api-v2.md (``ReportIn``); WLAN-Felder nur bei WLAN."""
    a = cfg["agent"]
    w = wlan or {}
    return {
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


def _post(client: httpx.Client, url: str, path: str, payload: dict, headers: dict,
          log: Callable[[str], None]) -> Optional[httpx.Response]:
    """Überträgt eine Meldung. Verbindungs- und Serverfehler (5xx) werden
    weitergereicht (-> Zwischenspeicher), ebenso ein abgelehntes Token
    (AuthError). Lehnt der Server die Meldung inhaltlich ab (übrige 4xx), wird
    sie verworfen, damit sie den Speicher nicht dauerhaft blockiert."""
    resp = client.post(f"{url}{path}", json=payload, headers=headers)
    if resp.status_code in (401, 403):
        raise AuthError(f"HTTP {resp.status_code}")
    if resp.status_code == 429:
        # Server sperrt nach falschen Tokens kurz: Meldung behalten, nicht verwerfen.
        raise AuthError("HTTP 429, zu viele Fehlversuche")
    if 400 <= resp.status_code < 500:
        log(f"[{time.strftime('%H:%M:%S')}] Server lehnt Meldung an {path} ab "
            f"(HTTP {resp.status_code}) - verworfen")
        return None
    resp.raise_for_status()
    return resp


def _commands_from(resp: Optional[httpx.Response]) -> list[dict]:
    if resp is None:
        return []
    try:
        data = resp.json()
    except Exception:
        return []
    cmds = data.get("commands") if isinstance(data, dict) else None
    return [c for c in cmds if isinstance(c, dict)] if isinstance(cmds, list) else []


class AgentCore:
    """Mess-Schleife, Übertragung, Aufträge und Statusbild des Agenten.

    ``on_status`` bekommt nach jeder Änderung eine Kopie von ``status``
    (für das Agent-Fenster). Alle Aufrufe sind thread-sicher.
    """

    def __init__(self, cfg: dict, targets: list[tuple[str, str]], client: httpx.Client,
                 outbox: Optional[Outbox] = None, log: Callable[[str], None] = print,
                 on_status: Optional[Callable[[dict], None]] = None,
                 trace_fn: Optional[Callable[[str], list]] = None,
                 wlan_fn: Optional[Callable[[], Optional[dict]]] = None,
                 mac_fn: Callable[[], Optional[str]] = local_mac,
                 trace_workers: int = 2,
                 wlan_problem_fn: Optional[Callable[[], Optional[str]]] = None) -> None:
        self.cfg = cfg
        self.a = cfg["agent"]
        self.url = str(self.a["server_url"]).rstrip("/")
        self.targets = targets
        self.client = client
        self.outbox = outbox
        self.log = log
        self.on_status = on_status
        self.headers = auth_headers(cfg)
        self.trace_fn = trace_fn or (lambda target: tracer.trace(target, max_hops=TRACE_MAX_HOPS))
        self.wlan_fn = wlan_fn or get_wlan_info
        if wlan_problem_fn is None and self.wlan_fn is get_wlan_info:
            wlan_problem_fn = wlan_utils.last_problem
        self.wlan_problem_fn = wlan_problem_fn
        self._mac_fallback = mac_fn() if mac_fn else None

        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self._send_lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=trace_workers, thread_name_prefix="nc-trace")
        self._seen_commands: collections.deque = collections.deque(maxlen=500)
        self._pending_measure: list[int] = []
        self._tracing: set[str] = set()
        self._trace_futures: set = set()
        self._last_anomaly_trace: dict[str, float] = {}
        self._poll_supported = True
        self._auth_logged = False
        self._last_wlan_problem: Optional[str] = None
        self._over_crit: dict[str, bool] = {}  # Ziel -> voriger Durchlauf über kritischer Schwelle

        self.status: dict = {
            "running": False,
            "device_name": self.a.get("device_name"), "floor": self.a.get("floor"),
            "server_url": self.url, "token_set": bool(self.headers),
            "server": "unknown",          # unknown | ok | offline | auth
            "server_detail": "",
            "server_since": None,
            "last_report_ts": None,
            "last_cycle_ts": None,
            "outbox": outbox.count() if outbox else 0,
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

    def _server_state(self, state: str, detail: str = "") -> None:
        if self.status.get("server") != state:
            self._set_status(server=state, server_detail=detail, server_since=time.time())
        elif detail != self.status.get("server_detail"):
            self._set_status(server_detail=detail)

    def _now(self) -> str:
        return time.strftime('%H:%M:%S')

    # ------------------------------------------------------------- Übertragung

    def deliver(self, payload: dict, path: str = REPORT_PATH) -> Optional[httpx.Response]:
        """Sendet eine Meldung; bei Ausfall in den Zwischenspeicher. Nach einem
        Ausfall: Ausfall-Ereignis anlegen und Gespeichertes nachliefern."""
        with self._send_lock:
            return self._deliver_locked(payload, path)

    def _deliver_locked(self, payload: dict, path: str) -> Optional[httpx.Response]:
        now_str = self._now()
        try:
            resp = _post(self.client, self.url, path, payload, self.headers, self.log)
        except AuthError as e:
            if not self._auth_logged:
                self.log(f"[{now_str}] Server lehnt das Agent-Token ab ({e}). Bitte in den Einstellungen "
                         "das Token aus den Server-Einstellungen eintragen. Meldungen werden zwischengespeichert.")
                self._auth_logged = True
            self._server_state("auth", "Agent-Token fehlt oder ist falsch")
            if self.outbox is not None:
                self.outbox.put(payload, path)
                self._set_status(outbox=self.outbox.count())
            return None
        except Exception as e:
            if self.outbox is None:
                self.log(f"[{now_str}] Übertragung an Server fehlgeschlagen: {e}")
                self._server_state("offline", str(e))
                return None
            self.outbox.put(payload, path)
            if self.outbox.offline_since is None:
                self.outbox.offline_since = float(payload.get("ts") or time.time())
                self.log(f"[{now_str}] Server nicht erreichbar ({e}) - Messungen werden zwischengespeichert")
            self._server_state("offline", str(e))
            self._set_status(outbox=self.outbox.count())
            return None

        self._auth_logged = False
        self._server_state("ok")
        if path == REPORT_PATH:
            self._set_status(last_report_ts=time.time())
        if self.outbox is None:
            return resp

        if self.outbox.offline_since is not None:
            start = self.outbox.offline_since
            end = float(payload.get("ts") or time.time())
            duration = max(0.0, end - start)
            self.outbox.offline_since = None
            self.outbox.put({
                "device_name": self.a["device_name"], "floor": self.a["floor"], "ts": start,
                "connection_type": self.status.get("connection_type"),
                "wlan_signal_percent": None, "wlan_channel": None,
                "agent_version": APP_VERSION, "measurements": [],
                "events": [{
                    "severity": "critical" if duration >= 60 else "warning",
                    "category": "disconnect",
                    "message": f"Diagnose-Server {duration:.0f} s nicht erreichbar "
                               f"({time.strftime('%H:%M:%S', time.localtime(start))} bis "
                               f"{time.strftime('%H:%M:%S', time.localtime(end))}) - "
                               f"Messwerte aus dieser Zeit wurden nachgeliefert",
                    "detail": {"duration_s": round(duration, 1)},
                }],
            })
            self.log(f"[{now_str}] Server wieder erreichbar nach {duration:.0f} s")

        try:
            def send(p: str, pl: dict) -> None:
                r = _post(self.client, self.url, p, pl, self.headers, self.log)
                if p == REPORT_PATH:
                    self._queue_commands(_commands_from(r))
            sent = self.outbox.flush(send)
            if sent:
                rest = self.outbox.count()
                self.log(f"[{now_str}] {sent} zwischengespeicherte Meldung(en) nachgeliefert"
                         + (f", {rest} ausstehend" if rest else ""))
        except Exception as e:
            self.log(f"[{now_str}] Nachliefern unterbrochen: {e}")
        self._set_status(outbox=self.outbox.count())
        return resp

    # ---------------------------------------------------------------- Messung

    def cycle(self) -> Optional[dict]:
        """Ein Messdurchlauf: alle Ziele gleichzeitig, WLAN nebenher, dann
        Report senden und mitgelieferte Aufträge annehmen."""
        ts = time.time()
        with ThreadPoolExecutor(max_workers=len(self.targets) + 1) as pool:
            wlan_future = pool.submit(self.wlan_fn)
            prev = dict(self._over_crit)
            results = list(pool.map(lambda t: _measure(t[0], t[1], self.cfg, prev.get(t[1], False)),
                                    self.targets))
            try:
                wlan = wlan_future.result()
            except Exception:
                wlan = None

        payload = build_payload(self.cfg, ts, results, wlan, self._mac_fallback)
        problem = self.wlan_problem_fn() if wlan is None and self.wlan_problem_fn else None
        if problem == wlan_utils.PROBLEM_LOCATION:
            # WLAN-Adapter vorhanden, Werte aber gesperrt (Windows 11 24H2 ohne
            # Ortungsfreigabe): nicht als LAN melden, WLAN-Felder bleiben leer.
            payload["connection_type"] = "WLAN"
        if problem == wlan_utils.PROBLEM_LOCATION and self._last_wlan_problem != problem:
            self.log(f"[{self._now()}] WLAN-Werte gesperrt: Windows verlangt die Ortungsfreigabe "
                     "(Einstellungen > Datenschutz > Ortung, 'Desktop-Apps Zugriff erlauben').")
        self._last_wlan_problem = problem

        thr = self.cfg["anomaly"]
        rows = []
        for m, _ in results:
            loss = 0.0 if not m["sent"] else round((1 - m["received"] / m["sent"]) * 100, 1)
            rows.append({
                "label": m["target_label"], "ip": m["target_ip"], "loss_percent": loss,
                "avg_latency_ms": m["avg_latency_ms"], "jitter_ms": m["jitter_ms"],
                "level": _level(loss, m["jitter_ms"] or 0, m["received"], thr,
                                sent=m["sent"], prev_over=prev.get(m["target_ip"], False)),
            })
            self._over_crit[m["target_ip"]] = loss >= 2 * thr["loss_percent_trigger"]
        self._set_status(last_cycle_ts=ts, connection_type=payload["connection_type"],
                         wlan=dict(wlan) if wlan else None, wlan_problem=problem,
                         measurements=rows, events_last_cycle=len(payload["events"]))

        resp = self.deliver(payload)
        n = len(payload["events"])
        if resp is not None:
            self.log(f"[{self._now()}] Messung übertragen ("
                     + ("OK" if not n else f"{n} Auffälligkeit(en) gemeldet") + ")")

        if thr.get("traceroute_on_anomaly"):
            for ev in payload["events"]:
                d = ev.get("detail") or {}
                if str(d.get("target_label", "")).startswith("Internet"):
                    self.maybe_anomaly_trace(d.get("target_ip"))

        pending, self._pending_measure = self._pending_measure, []
        for cid in pending:
            self.post_result(cid, {"ok": resp is not None, "report_ts": ts,
                                   "events": n, "measurements": len(rows)})

        self._queue_commands(_commands_from(resp))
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

    def post_result(self, command_id: int, result: dict) -> bool:
        """Meldet ein Auftragsergebnis (ohne Zwischenspeicher: Ergebnisse sind
        nur kurz von Wert, der Server lässt offene Aufträge ohnehin verfallen)."""
        try:
            resp = self.client.post(f"{self.url}{COMMANDS_PATH}/{command_id}/result",
                                    json={"device_name": self.a["device_name"], "result": result},
                                    headers=self.headers)
            return resp.status_code < 400
        except Exception:
            return False

    def poll_commands(self) -> None:
        """Zusatzabfrage zwischen zwei Reports (nur bei langen Intervallen)."""
        if not self._poll_supported or self.status.get("server") != "ok":
            return
        try:
            resp = self.client.get(f"{self.url}{COMMANDS_PATH}",
                                   params={"device": self.a["device_name"]}, headers=self.headers)
        except Exception:
            return
        if resp.status_code in (404, 405, 501):
            self._poll_supported = False  # älterer Server ohne Befehlskanal
            return
        if resp.status_code < 400:
            self._queue_commands(_commands_from(resp))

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
            self._tracing.add(target)
            running = len(self._tracing)
        self._set_status(traces_running=running)
        fut = self._pool.submit(self._trace_job_safe, target, trigger, command_id)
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
        resp = self.deliver(payload, TRACEROUTE_PATH)
        tr_id = None
        if resp is not None:
            try:
                tr_id = resp.json().get("id")
            except Exception:
                pass
        summary = error or tracer.summarize(hops, target)
        self.log(f"[{self._now()}] Traceroute zu {target}: {summary}"
                 + ("" if resp is not None else " (zwischengespeichert)"))
        with self._state_lock:
            self._tracing.discard(target)
            running = len(self._tracing)
        self._set_status(traces_running=running, last_traceroute={
            "ts": started, "target": target, "trigger": trigger, "hops": len(hops),
            "summary": summary, "ok": error is None and bool(hops), "id": tr_id,
            "sent": resp is not None})
        return tr_id

    # ------------------------------------------------------------------ Marker

    def mark_now(self, note: str = "Am Agent markiert") -> None:
        """'Es ruckelt gerade': Marker beim Server setzen. Stößt der Server
        selbst keine Traceroute an (älterer Server, Diagnose-Paket noch nicht da
        oder offline), misst der Agent sie selbst (Auslöser ``manual``)."""
        dev = self.a["device_name"]
        server_traces = False
        try:
            resp = self.client.post(f"{self.url}{MARK_PATH}", json={"note": note, "device_name": dev},
                                    headers=self.headers)
            if resp.status_code in (404, 405, 501):
                resp = self.client.post(f"{self.url}{MARK_V1_PATH}", json={"note": f"{dev}: {note}"},
                                        headers=self.headers)
            elif resp.status_code < 400:
                try:
                    server_traces = bool(resp.json().get("commands"))
                except Exception:
                    pass
            ok = resp.status_code < 400
        except Exception:
            ok = False
        self.log(f"[{self._now()}] Marker " + ("gesetzt" if ok else "konnte nicht gesendet werden")
                 + (" - Server stößt Traceroute an" if server_traces else ""))
        if not server_traces:
            self.start_trace(self.default_trace_target(), "manual")
        self.wake.set()  # sofort messen, damit Aufträge gleich abgeholt werden

    # ------------------------------------------------------------------ Ablauf

    def wait_next(self, started: float, interval: float) -> None:
        """Wartet bis zum nächsten Durchlauf (Intervall ab Messbeginn). Ein
        'sofort messen' oder Stopp beendet das Warten vorzeitig; bei langen
        Intervallen werden zwischendurch Aufträge abgefragt."""
        deadline = started + max(0.5, interval)
        poll = interval > 2 * COMMAND_POLL_SECONDS
        while not self.stop_event.is_set():
            remaining = deadline - time.time()
            if remaining <= 0:
                return
            step = min(remaining, COMMAND_POLL_SECONDS) if poll else remaining
            if self.wake.wait(step):
                self.wake.clear()
                return
            if poll and not self.stop_event.is_set():
                self.poll_commands()

    def run(self) -> None:
        interval = float(self.a.get("report_interval_seconds", 10))
        self._set_status(running=True)
        try:
            while not self.stop_event.is_set():
                started = time.time()
                try:
                    self.cycle()
                except Exception as e:  # ein Fehler darf die Schleife nicht beenden
                    self.log(f"[{self._now()}] Messdurchlauf fehlgeschlagen: {e}")
                self.wait_next(started, interval)
        finally:
            self._set_status(running=False, traces_running=0)

    def stop(self) -> None:
        self.stop_event.set()
        self.wake.set()

    def close(self, timeout: float = CLOSE_WAIT_S) -> bool:
        """Beendet den Traceroute-Pool: wartende Aufträge verfallen, laufende
        bekommen bis zu ``timeout`` Sekunden, um ihr Ergebnis noch zu senden.
        Erst danach dürfen Client und Zwischenspeicher geschlossen werden.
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


def main() -> None:
    if len(sys.argv) >= 2:
        cfg = load_config(sys.argv[1])
        cfg.setdefault("anomaly", {}).setdefault("traceroute_on_anomaly", True)
    else:
        # Ohne Argument: Einstellungen aus agent.db (gepflegt über das Fenster)
        import agent_settings
        agent_settings.init()
        cfg = agent_settings.to_agent_cfg(agent_settings.load())
        print("[nc-agent] Einstellungen aus agent.db geladen")
    a = cfg["agent"]
    targets = build_targets(cfg)

    print(f"[nc-agent] {APP_VERSION} - Gerät '{a['device_name']}' ({a['floor']}) -> {a['server_url']}")
    print(f"[nc-agent] Ziele: {', '.join(label for label, _ in targets)}")

    outbox = Outbox(OUTBOX_PATH)
    with httpx.Client(timeout=10.0) as client:
        core = AgentCore(cfg, targets, client, outbox=outbox)
        try:
            core.run()
        except KeyboardInterrupt:
            core.stop()
        finally:
            core.close()
            outbox.close()


if __name__ == "__main__":
    main()
