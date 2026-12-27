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
- **Kopplung (2.1, P13):** Ein per Code gekoppelter Agent (``pairing.py``) hat
  ein eigenes Token und wertet nicht nach eigenen Regeln aus: Takt, Pings,
  Ziele und Schwellen kommen vom Server und werden alle
  ``CONFIG_REFRESH_SECONDS`` neu geholt (``GET /api/v2/agent/config``).

Alle Ziele werden gleichzeitig gemessen, damit jedes Ziel lückenlos beobachtet
wird. Ist der Server nicht erreichbar, werden Reports und Traceroutes
zwischengespeichert (outbox.py) und später nachgeliefert, samt einem Ereignis
zum Ausfall.

Seit 2.1 steckt der Messkern in ``ncommon.measure`` (gemeinsam mit der Messung im
Server-Prozess); dieses Modul ergänzt HTTP, Zwischenspeicher und Server-Status.
Reports tragen die feste Geräte-ID des PCs (``device_id``).

Nutzung ohne Fenster:
    python agent.py              (Einstellungen aus agent.db)
    python agent.py config.yaml  (alte YAML-Konfiguration)
"""
from __future__ import annotations

import _paths  # noqa: F401  - macht ncommon importierbar

import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import httpx
import yaml

import tracer  # noqa: F401  - Verweis auf ncommon.measure.tracer (Tests, Fenster)
import wlan_utils  # noqa: F401  - Verweis auf ncommon.measure.wlan
from ncommon.measure import core as measure_core
from ncommon.measure import device_id as device_id_mod
from ncommon.measure import probe
from ncommon.measure.core import (ANOMALY_TRACE_COOLDOWN_S, CLOSE_WAIT_S, MAX_PENDING_MEASURE,  # noqa: F401
                                  MAX_TRACE_QUEUE, TRACE_MAX_HOPS, MeasureCore)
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

# Zusatzabfrage der Aufträge bei langen Meldeintervallen (gilt für den Messkern).
COMMAND_POLL_SECONDS = measure_core.COMMAND_POLL_SECONDS

# Gekoppelte Agenten holen die Vorgaben des Servers so oft neu.
CONFIG_REFRESH_SECONDS = 300

# Antwort des Servers, wenn er diesen PC schon selbst misst (gleiche Geräte-ID).
STATUS_DUPLICATE = "duplicate"


class AuthError(Exception):
    """Server verlangt ein (anderes) Agent-Token (HTTP 401/403)."""


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


build_targets = probe.build_targets
local_mac = probe.local_mac
_is_critical = probe.is_critical
_level = probe.level
build_payload = probe.build_payload


def _measure(label: str, ip: str, cfg: dict, prev_over: bool = False) -> tuple[dict, Optional[dict]]:
    """Misst ein Ziel (``probe.measure_target`` mit dem Ping dieses Moduls)."""
    return probe.measure_target(label, ip, cfg, prev_over, ping_fn=ping_host)


def auth_headers(cfg: dict) -> dict:
    token = str(cfg.get("agent", {}).get("agent_token") or "").strip()
    return {"X-Agent-Token": token} if token else {}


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


def _json(resp: Optional[httpx.Response]) -> dict:
    if resp is None:
        return {}
    try:
        data = resp.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _commands_from(resp: Optional[httpx.Response]) -> list[dict]:
    cmds = _json(resp).get("commands")
    return [c for c in cmds if isinstance(c, dict)] if isinstance(cmds, list) else []


class AgentCore(MeasureCore):
    """Messkern (ncommon.measure) mit HTTP-Übertragung, Zwischenspeicher und
    Server-Status für das Agent-Fenster.

    ``on_status`` bekommt nach jeder Änderung eine Kopie von ``status``.
    ``device_id``: feste Geräte-ID dieses PCs (``ncommon.measure.device_id``);
    misst der Server denselben PC schon selbst, antwortet er mit
    ``status: "duplicate"`` und speichert den Report nicht.
    """

    def __init__(self, cfg: dict, targets: list[tuple[str, str]], client: httpx.Client,
                 outbox: Optional[Outbox] = None, log: Callable[[str], None] = print,
                 on_status: Optional[Callable[[dict], None]] = None,
                 trace_fn: Optional[Callable[[str], list]] = None,
                 wlan_fn: Optional[Callable[[], Optional[dict]]] = None,
                 mac_fn: Callable[[], Optional[str]] = local_mac,
                 trace_workers: int = 2,
                 wlan_problem_fn: Optional[Callable[[], Optional[str]]] = None,
                 device_id: Optional[str] = None,
                 on_config: Optional[Callable[[dict], None]] = None) -> None:
        # get_wlan_info aus diesem Modul (beim Erzeugen nachgeschlagen, damit Tests/Proben es ersetzen können)
        super().__init__(cfg, targets, log=log, on_status=on_status, trace_fn=trace_fn,
                         wlan_fn=wlan_fn or get_wlan_info,
                         mac_fn=mac_fn, trace_workers=trace_workers, wlan_problem_fn=wlan_problem_fn,
                         measure_fn=_measure, device_id=device_id)
        self.url = str(self.a["server_url"]).rstrip("/")
        self.client = client
        self.outbox = outbox
        self.headers = auth_headers(cfg)
        self._send_lock = threading.RLock()
        self._poll_supported = True
        self._auth_logged = False
        self._duplicate_logged = False
        self.paired = bool(self.a.get("paired"))
        self.on_config = on_config
        self._config_checked = time.time() if self.paired else 0.0
        self.status.update({
            "server_url": self.url, "token_set": bool(self.headers), "paired": self.paired,
            "server": "unknown",          # unknown | ok | offline | auth | duplicate
            "server_detail": "",
            "server_since": None,
            "last_report_ts": None,
            "outbox": outbox.count() if outbox else 0,
        })

    # ------------------------------------------------------------------ Status

    def _server_state(self, state: str, detail: str = "") -> None:
        if self.status.get("server") != state:
            self._set_status(server=state, server_detail=detail, server_since=time.time())
        elif detail != self.status.get("server_detail"):
            self._set_status(server_detail=detail)

    # ------------------------------------------------------------- Übertragung

    @staticmethod
    def _is_duplicate(resp: httpx.Response, path: str) -> bool:
        return path == REPORT_PATH and _json(resp).get("status") == STATUS_DUPLICATE

    def _state_after(self, resp: httpx.Response, path: str) -> str:
        """Server-Status nach einer angenommenen Meldung. Nur ein Report sagt, ob der
        Server diesen PC selbst misst; eine Traceroute ändert daran nichts."""
        if path == REPORT_PATH:
            return STATUS_DUPLICATE if self._is_duplicate(resp, path) else "ok"
        return STATUS_DUPLICATE if self.status.get("server") == STATUS_DUPLICATE else "ok"

    def submit_report(self, payload: dict) -> Optional[list[dict]]:
        resp = self.deliver(payload)
        if resp is None:
            return None
        if _json(resp).get("status") == STATUS_DUPLICATE:
            if not self._duplicate_logged:
                self.log(f"[{self._now()}] Der Server misst diesen PC schon selbst (gleiche Geräte-ID) - "
                         "Meldungen dieses Agenten werden dort nicht gespeichert. Den Agenten auf diesem PC "
                         "kann man beenden oder in den Server-Einstellungen die eigene Messung ausschalten.")
                self._duplicate_logged = True
        else:
            self._duplicate_logged = False
        return _commands_from(resp)

    def submit_traceroute(self, payload: dict) -> tuple[bool, Optional[int]]:
        resp = self.deliver(payload, TRACEROUTE_PATH)
        if resp is None:
            return False, None
        tr_id = _json(resp).get("id")
        return True, tr_id if isinstance(tr_id, int) else None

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
                hint = ("Der Agent wurde am Server wohl entfernt: bitte neu koppeln (Einstellungen → Mit Server "
                        "koppeln)." if self.paired else
                        "Bitte mit dem Server koppeln oder in den Einstellungen das Token aus den "
                        "Server-Einstellungen eintragen.")
                self.log(f"[{now_str}] Server lehnt das Agent-Token ab ({e}). {hint} "
                         "Meldungen werden zwischengespeichert.")
                self._auth_logged = True
            self._server_state("auth", "Neu koppeln nötig" if self.paired else "Agent-Token fehlt oder ist falsch")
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
        state = self._state_after(resp, path)
        self._server_state(state, "Server misst diesen PC selbst" if state == STATUS_DUPLICATE else "")
        if path == REPORT_PATH:
            self._set_status(last_report_ts=time.time())
        if self.outbox is None:
            return resp

        if self.outbox.offline_since is not None:
            start = self.outbox.offline_since
            end = float(payload.get("ts") or time.time())
            duration = max(0.0, end - start)
            self.outbox.offline_since = None
            gap = {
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
            }
            if self.device_id:
                gap["device_id"] = self.device_id
            self.outbox.put(gap)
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

    # ---------------------------------------------------- Vorgaben des Servers

    def cycle(self) -> Optional[dict]:
        self.maybe_refresh_config()
        return super().cycle()

    def maybe_refresh_config(self, now: Optional[float] = None) -> bool:
        """Gekoppelt: alle CONFIG_REFRESH_SECONDS die Vorgaben holen und übernehmen."""
        if not self.paired:
            return False
        now = time.time() if now is None else now
        if now - self._config_checked < CONFIG_REFRESH_SECONDS:
            return False
        self._config_checked = now
        import pairing
        token = self.headers.get("X-Agent-Token", "")
        cfg = pairing.fetch_config(self.client, self.url, token) if token else None
        return self.apply_server_config(cfg) if cfg else False

    def apply_server_config(self, sc: dict) -> bool:
        """Übernimmt Vorgaben (Schlüssel wie GET /api/v2/agent/config) in den laufenden
        Messkern. True, wenn sich etwas geändert hat."""
        before = (dict(self.a), dict(self.cfg["targets"]), dict(self.cfg["anomaly"]))
        a, t, an = self.a, self.cfg["targets"], self.cfg["anomaly"]
        for key in ("report_interval_seconds", "ping_count"):
            if key in sc:
                a[key] = int(sc[key])
        if sc.get("gateway"):
            t["gateway"] = sc["gateway"]
        if isinstance(sc.get("internet"), list) and sc["internet"]:
            t["internet"] = list(sc["internet"])
        for key in ("loss_percent_trigger", "jitter_ms_trigger", "traceroute_on_anomaly"):
            if key in sc:
                an[key] = sc[key]
        if (dict(a), dict(t), dict(an)) == before:
            return False
        self.targets = build_targets(self.cfg)
        self.log(f"[{self._now()}] Neue Vorgaben vom Server übernommen (Takt {a['report_interval_seconds']} s, "
                 f"Ziele: {', '.join(label for label, _ in self.targets)})")
        if self.on_config:
            try:
                self.on_config(dict(sc))
            except Exception:  # noqa: BLE001
                pass
        return True

    # --------------------------------------------------------------- Aufträge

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

    def can_poll(self) -> bool:
        # Misst der Server diesen PC selbst, holt der Agent keine Aufträge ab: sie gehören
        # der Messung im Server-Prozess (gleicher Gerätename).
        return self._poll_supported and self.status.get("server") == "ok"

    def fetch_commands(self) -> list[dict]:
        resp = self.client.get(f"{self.url}{COMMANDS_PATH}",
                               params={"device": self.a["device_name"]}, headers=self.headers)
        if resp.status_code in (404, 405, 501):
            self._poll_supported = False  # älterer Server ohne Befehlskanal
            return []
        return _commands_from(resp) if resp.status_code < 400 else []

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
                server_traces = bool(_json(resp).get("commands"))
            ok = resp.status_code < 400
        except Exception:
            ok = False
        self.log(f"[{self._now()}] Marker " + ("gesetzt" if ok else "konnte nicht gesendet werden")
                 + (" - Server stößt Traceroute an" if server_traces else ""))
        if not server_traces:
            self.start_trace(self.default_trace_target(), "manual")
        self.wake.set()  # sofort messen, damit Aufträge gleich abgeholt werden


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
        on_config = None
        if len(sys.argv) < 2:
            import agent_settings
            on_config = agent_settings.update_server_config
        core = AgentCore(cfg, targets, client, outbox=outbox, device_id=device_id_mod.device_id(),
                         on_config=on_config)
        try:
            core.run()
        except KeyboardInterrupt:
            core.stop()
        finally:
            core.close()
            outbox.close()


if __name__ == "__main__":
    main()
