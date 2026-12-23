"""Verteilt Ereignisse und Störungsfälle auf die eingerichteten Kanäle.

Ablauf
- Ein Listener (core.events.add_listener) legt jedes neue Ereignis in eine Queue.
- Der Loop "notify_dispatch" ruft alle TICK_SECONDS step() auf.
- step() filtert (Mindest-Schwere, Kategorie-Schalter, Marker), sammelt und verschickt:
  * Zurückhalten: Ein Ereignis ohne Störungsfall wartet, bis die nächste Diagnose-Runde gelaufen
    ist (höchstens LOOSE_HOLD_SECONDS = 35 s, kritische höchstens 40 s) und wird dann neu
    zugeordnet. So kommen Folge-Ereignisse offener Fälle nicht einzeln noch einmal.
  * Bündelung: Nach einer Ruhephase geht die erste Meldung sofort raus. Was danach
    innerhalb von notify_bundle_minutes kommt, wird gesammelt und am Ende des Fensters
    als eine Nachricht verschickt (0 = alles sofort).
  * Störungsfälle (Paket P3): Gehört ein Ereignis zu einem Störungsfall, wird der Fall
    gemeldet ("Störung: …") und spätere Ereignisse desselben Falls nicht erneut. Ist der
    Fall geschlossen, kommt "Behoben: …". Neue offene Fälle werden auch ohne eigenes
    Ereignis gemeldet, wenn ihre Schwere reicht.
  * Ruhezeit (notify_quiet_hours_start/_end): nichts wird verschickt; danach kommt eine
    Zusammenfassung "Während der Ruhezeit". Mit notify_quiet_critical (Standard an) gehen
    kritische Meldungen trotzdem sofort raus, der Rest wartet auf die Zusammenfassung.
  * notify_dashboard_url: jede Nachricht verlinkt auf das Dashboard bzw. die Störung.
- Mail-Cooldown (mail_instant_cooldown_minutes): Was in der Pause kommt, wird nicht verworfen,
  sondern nach Ablauf gesammelt als eine Mail nachgeholt (auch „Behoben“ und Kritisches).
- Jeder Versuch steht in notify_log (sent | failed | suppressed). Schlägt ein Kanal fehl,
  entsteht ein Ereignis notify_failed (höchstens einmal je Stunde und Kanal).
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from nc.core import events as core_events
from nc.core.registry import register_loop
from nc.db import repo_events, repo_incidents, repo_notify_log, repo_settings
from nc.notify import channels, policy
from nc.notify.channels import Message
from nc.settings import store as settings

log = logging.getLogger("nc.notify")

TICK_SECONDS = 5
# Lose Ereignisse (noch keinem Störungsfall zugeordnet) warten eine Diagnose-Runde (30 s) ab, bevor sie
# einzeln gemeldet werden; kritische höchstens CRITICAL_MAX_DELAY.
LOOSE_HOLD_SECONDS = 35
CRITICAL_MAX_DELAY = 40
MAX_QUEUE = 2000
MAX_LINES = 15
FAIL_EVENT_COOLDOWN = 3600

_queue: deque = deque(maxlen=MAX_QUEUE)
_qlock = threading.Lock()


@core_events.add_listener
def on_event(event: dict) -> None:
    """Läuft im Thread von emit(): nur einreihen."""
    with _qlock:
        _queue.append(event)


def _drain() -> list[dict]:
    with _qlock:
        items = list(_queue)
        _queue.clear()
    return items


def _fmt_time(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _event_line(e: dict) -> str:
    where = f" ({e['device_name']})" if e.get("device_name") and e["device_name"] not in (e.get("message") or "") else ""
    return f"{_fmt_time(e['ts'])}  {e.get('message', '')}{where}"


def _incident_severity(inc: dict, evs: list[dict]) -> str:
    """Schwere eines offenen Falls wie in der Übersicht (engine.incident_level): Stufe des Befunds
    (scope.level, ältere Fälle scope.severity), critical bei einem kritischen Ereignis, aber nur
    warning, solange der Befund unsicher ist (Konfidenz unter 0,6)."""
    from nc.diagnosis.engine import incident_level
    return incident_level({**inc, "status": "open"}, any(e.get("severity") == "critical" for e in evs))


@dataclass
class _Item:
    """Ein Baustein einer Nachricht: Ereignisse ohne Fall, ein neuer Fall oder ein behobener Fall."""
    kind: str                      # events | incident | resolved
    severity: str
    ts: float
    events: list[dict] = field(default_factory=list)
    incident: dict | None = None


@dataclass
class Dispatcher:
    pending: list[_Item] = field(default_factory=list)
    notified: dict[int, dict] = field(default_factory=dict)   # offene, bereits gemeldete Fälle
    held: list[tuple[dict, float]] = field(default_factory=list)   # lose Ereignisse (Ereignis, angekommen)
    last_flush_ts: float = 0.0
    quiet_held: bool = False
    baseline_done: bool = False
    suppressed: int = 0
    started_ts: float = field(default_factory=time.time)

    # --- Sammeln ------------------------------------------------------------

    def _baseline(self) -> None:
        """Beim Start schon offene Fälle nicht erneut melden (sie wurden vor einem Neustart schon
        gemeldet), ihr Ende aber schon. Maßgeblich sind die IDs der Fälle, die vor der ersten
        Diagnose-Runde offen waren – nicht opened_ts: Die erste Runde nach dem Start öffnet Fälle mit
        opened_ts in der Vergangenheit (Beginn des Befunds), die sind trotzdem neu."""
        from nc.diagnosis import engine
        with engine._lock:                 # keine Runde dazwischen
            snap = engine.startup_open_ids()
            ids = set(snap[1]) if snap is not None and snap[0] >= self.started_ts - 1 else None
            for inc in repo_incidents.list_open():
                # Ohne Runde seit dem Start kann nur ein Marker einen Fall geöffnet haben (opened_ts = jetzt).
                old = inc["id"] in ids if ids is not None else inc["opened_ts"] < self.started_ts
                if old:
                    self.notified[inc["id"]] = inc
        self.baseline_done = True

    def _pending_incident_ids(self) -> set[int]:
        return {i.incident["id"] for i in self.pending if i.kind == "incident"}

    def _to_incident(self, e: dict, inc_id: int) -> bool:
        """Ereignis einem Fall zuordnen. False = Fall nicht (mehr) offen, Ereignis bleibt lose."""
        if inc_id in self.notified:
            self.suppressed += 1
            return True
        if inc_id in self._pending_incident_ids():
            for item in self.pending:
                if item.kind == "incident" and item.incident["id"] == inc_id:
                    item.events.append(e)
                    item.severity = policy.worst([item.severity, e.get("severity")])
            return True
        inc = repo_incidents.get(inc_id)
        if inc and inc["status"] == "open":
            self.pending.append(_Item("incident", policy.worst([e.get("severity")]), e["ts"], [e], inc))
            return True
        return False

    def _release_due(self, e: dict, arrived: float, now: float) -> bool:
        """Loses Ereignis jetzt freigeben? Nach einer abgeschlossenen Diagnose-Runde, die nach seiner
        Ankunft begann (dann hätte sie es zugeordnet), spätestens nach LOOSE_HOLD_SECONDS, kritische
        spätestens nach CRITICAL_MAX_DELAY."""
        from nc.diagnosis import engine
        limit = min(LOOSE_HOLD_SECONDS, CRITICAL_MAX_DELAY) if e.get("severity") == "critical" \
            else LOOSE_HOLD_SECONDS
        return now - arrived >= limit or engine.last_cycle_started_ts >= arrived

    def collect(self, s: dict, now: float) -> None:
        if not self.baseline_done:
            self._baseline()
        loose: list[dict] = []
        new_events = [e for e in _drain() if policy.event_qualifies(e, s)]
        for e in new_events:
            inc_id = repo_incidents.incident_for_event(e["id"]) if e.get("id") else None
            if inc_id is None or not self._to_incident(e, inc_id):
                # Noch keinem Fall zugeordnet: Die Diagnose (alle 30 s) ordnet Folge-Ereignisse offener
                # Fälle erst in ihrer nächsten Runde zu. Bis dahin zurückhalten, dann neu prüfen.
                self.held.append((e, now))
        still: list[tuple[dict, float]] = []
        for e, arrived in self.held:
            inc_id = repo_incidents.incident_for_event(e["id"]) if e.get("id") else None
            if inc_id is not None and self._to_incident(e, inc_id):
                continue
            if self._release_due(e, arrived, now):
                loose.append(e)
            else:
                still.append((e, arrived))
        self.held = still
        if loose:
            self.pending.append(_Item("events", policy.worst(e.get("severity") for e in loose),
                                      min(e["ts"] for e in loose), loose))

        # Neue offene Fälle ohne eigenes (gemeldetes) Ereignis
        min_rank = policy.rank(s["notify_min_severity"])
        for inc in repo_incidents.list_open():
            if inc["id"] in self.notified or inc["id"] in self._pending_incident_ids():
                continue
            evs = repo_events.get_many(repo_incidents.event_ids(inc["id"]))
            evs = [e for e in evs if e.get("category") not in policy.NEVER_NOTIFY]
            sev = _incident_severity(inc, evs)
            if policy.rank(sev) >= min_rank:
                self.pending.append(_Item("incident", sev, inc["opened_ts"], evs, inc))

        # Behobene Fälle
        for inc_id in list(self.notified):
            inc = repo_incidents.get(inc_id)
            if inc is None:
                self.notified.pop(inc_id, None)
            elif inc["status"] != "open":
                self.notified.pop(inc_id, None)
                self.pending.append(_Item("resolved", "info", inc.get("closed_ts") or now, [], inc))

    # --- Entscheiden --------------------------------------------------------

    def due(self, s: dict, now: float) -> bool:
        if not self.pending:
            return False
        if policy.in_quiet_hours(s, now):
            self.quiet_held = True
            return False
        if self.quiet_held:
            return True
        window = max(0, int(s["notify_bundle_minutes"])) * 60
        return now - self.last_flush_ts >= window

    # --- Nachricht bauen ----------------------------------------------------

    def take_critical(self) -> list[_Item]:
        """Kritische Bausteine aus pending herauslösen (für den Durchbruch in der Ruhezeit).
        Bei losen Ereignissen werden nur die kritischen Ereignisse herausgenommen."""
        crit: list[_Item] = []
        rest: list[_Item] = []
        for i in self.pending:
            if i.kind == "incident" and i.severity == "critical":
                crit.append(i)
            elif i.kind == "events" and any(e.get("severity") == "critical" for e in i.events):
                hot = [e for e in i.events if e.get("severity") == "critical"]
                cold = [e for e in i.events if e.get("severity") != "critical"]
                crit.append(_Item("events", "critical", min(e["ts"] for e in hot), hot))
                if cold:
                    rest.append(_Item("events", policy.worst(e.get("severity") for e in cold),
                                      min(e["ts"] for e in cold), cold))
            else:
                rest.append(i)
        self.pending = rest
        return crit

    def build(self, s: dict, items: list[_Item] | None = None, breakthrough: bool = False) -> Message:
        """Nachricht aus pending (oder den übergebenen Bausteinen) bauen.
        breakthrough: kritische Meldung, die trotz Ruhezeit sofort verschickt wird."""
        items = sorted(self.pending if items is None else items, key=lambda i: i.ts)
        severity = policy.worst(i.severity for i in items if i.kind != "resolved") if any(
            i.kind != "resolved" for i in items) else "info"
        all_events = [e for i in items for e in i.events]
        incident_id = next((i.incident["id"] for i in items if i.incident), None)

        def incident_lines(i: _Item) -> list[str]:
            inc = i.incident
            if i.kind == "resolved":
                dur = ""
                if inc.get("closed_ts") and inc.get("opened_ts"):
                    dur = f" nach {max(1, round((inc['closed_ts'] - inc['opened_ts']) / 60))} min"
                return [f"Behoben{dur}: {inc['title']}"]
            lines = [f"Störung seit {_fmt_time(inc['opened_ts'])}: {inc['title']}"]
            if inc.get("confidence") is not None:
                lines[0] += f" (Sicherheit {round(inc['confidence'] * 100)} %)"
            lines += ["  " + _event_line(e) for e in i.events[:5]]
            if len(i.events) > 5:
                lines.append(f"  … und {len(i.events) - 5} weitere Ereignisse")
            return lines

        if len(items) == 1 and items[0].kind in ("incident", "resolved"):
            i = items[0]
            prefix = "Behoben" if i.kind == "resolved" else "Störung"
            title, kind = f"{prefix}: {i.incident['title']}", i.kind
            body = "\n".join(incident_lines(i))
        elif len(items) == 1 and len(items[0].events) == 1:
            e = items[0].events[0]
            title, kind = e.get("message", "Auffälligkeit"), "events"
            body = _event_line(e)
        else:
            n_inc = sum(1 for i in items if i.kind == "incident")
            n_ev = sum(len(i.events) for i in items if i.kind == "events")
            n_res = sum(1 for i in items if i.kind == "resolved")
            parts = []
            if n_inc:
                parts.append(f"{n_inc} Störung{'en' if n_inc > 1 else ''}")
            if n_ev:
                parts.append(f"{n_ev} Auffälligkeit{'en' if n_ev > 1 else ''}")
            if n_res:
                parts.append(f"{n_res} behoben")
            title, kind = ", ".join(parts) or "Meldungen", "events"
            lines: list[str] = []
            for i in items:
                if i.kind == "events":
                    lines += [_event_line(e) for e in i.events]
                else:
                    lines += incident_lines(i)
            if len(lines) > MAX_LINES:
                lines = lines[:MAX_LINES] + [f"… und {len(lines) - MAX_LINES} weitere Zeilen (siehe Dashboard)"]
            body = "\n".join(lines)

        if breakthrough:
            body += "\n(Kritisch - trotz Ruhezeit sofort gemeldet, der Rest folgt danach gesammelt.)"
        elif self.quiet_held:
            kind = "quiet_summary"
            body = (f"Während der Ruhezeit ({s['notify_quiet_hours_start']}–{s['notify_quiet_hours_end']}) "
                    f"gesammelt:\n" + body)
        if self.suppressed and not breakthrough:
            body += f"\n({self.suppressed} weitere Ereignisse zu bereits gemeldeten Störungen)"
        url = dashboard_link(s, incident_id)
        if url:
            body += f"\n\nDashboard: {url}"
        return Message(title=title, body=body, severity=severity, kind=kind,
                       incident_id=incident_id, events=all_events, url=url)

    # --- Versenden ----------------------------------------------------------

    def flush(self, s: dict, now: float) -> Message | None:
        msg = self.build(s)
        deliver(s, msg)
        for i in self.pending:
            if i.kind == "incident":
                self.notified[i.incident["id"]] = i.incident
        self.pending.clear()
        self.quiet_held = False
        self.suppressed = 0
        self.last_flush_ts = now
        return msg

    def breakthrough(self, s: dict, now: float) -> Message | None:
        """In der Ruhezeit: kritische Bausteine sofort verschicken (notify_quiet_critical)."""
        if not s.get("notify_quiet_critical", True) or not policy.in_quiet_hours(s, now):
            return None
        crit = self.take_critical()
        if not crit:
            return None
        msg = self.build(s, crit, breakthrough=True)
        deliver(s, msg)
        for i in crit:
            if i.kind == "incident":
                self.notified[i.incident["id"]] = i.incident
        self.last_flush_ts = now
        if self.pending:
            self.quiet_held = True
        return msg

    def step(self, now: float | None = None) -> Message | None:
        now = now if now is not None else time.time()
        s = settings.get_all(mask_secrets=False)
        flush_mail_held(s, now)
        self.collect(s, now)
        msg = self.breakthrough(s, now)
        if msg is not None:
            return msg
        if self.due(s, now):
            return self.flush(s, now)
        return None


def dashboard_link(s: dict, incident_id: int | None = None) -> str | None:
    """Link aufs Dashboard (bzw. die Störung) aus notify_dashboard_url; leer = kein Link."""
    base = str(s.get("notify_dashboard_url") or "").strip().rstrip("/")
    if not base.lower().startswith(("http://", "https://")):
        return None
    return f"{base}/#/incidents/{incident_id}" if incident_id else f"{base}/"


def _mail_cooldown_active(s: dict, now: float) -> bool:
    last = repo_settings.get("mail_last_instant_ts", 0) or 0
    return now - float(last) < max(1, int(s["mail_instant_cooldown_minutes"])) * 60


# Im Mail-Cooldown zurückgehaltene Meldungen; nach Ablauf gesammelt als eine Mail nachgeholt
# (nur im Speicher: ein Neustart verwirft sie).
_mail_held: list[Message] = []
_mail_lock = threading.Lock()
MAIL_HELD_MAX = 50


def _hold_mail(msg: Message) -> None:
    with _mail_lock:
        _mail_held.append(msg)
        del _mail_held[:-MAIL_HELD_MAX]


def flush_mail_held(s: dict, now: float) -> Message | None:
    """Nach Ablauf des Mail-Cooldowns die zurückgehaltenen Meldungen gesammelt per Mail nachholen."""
    with _mail_lock:
        if not _mail_held or _mail_cooldown_active(s, now):
            return None
        held = list(_mail_held)
        _mail_held.clear()
    if "mail" not in {c.name for c in channels.active(s)}:
        return None
    lines: list[str] = []
    for m in sorted(held, key=lambda m: m.ts):
        lines.append(f"{_fmt_time(m.ts)}  {m.title}")
        body = m.body.split("\n\nDashboard:")[0]
        lines += ["  " + ln for ln in body.splitlines()[:6] if ln.strip() and ln.strip() != m.title]
    resolved = sum(1 for m in held if m.kind == "resolved")
    severity = policy.worst(m.severity for m in held if m.kind != "resolved") \
        if any(m.kind != "resolved" for m in held) else "info"
    title = f"{len(held)} Meldung{'en' if len(held) > 1 else ''} während der Mail-Pause"
    if resolved:
        title += f" ({resolved} behoben)"
    body = (f"Wegen des Mail-Abstands ({s['mail_instant_cooldown_minutes']} min) gesammelt:\n"
            + "\n".join(lines))
    url = dashboard_link(s, held[-1].incident_id if len(held) == 1 else None)
    if url:
        body += f"\n\nDashboard: {url}"
    msg = Message(title=title, body=body, severity=severity, kind="mail_digest",
                  incident_id=next((m.incident_id for m in held if m.incident_id), None),
                  events=[e for m in held for e in m.events], ts=now, url=url)
    deliver(s, msg, only=["mail"])
    return msg


def deliver(s: dict, msg: Message, only: list[str] | None = None) -> dict[str, str]:
    """Verschickt msg über alle eingerichteten Kanäle (oder nur die genannten).
    Gibt {kanal: 'sent' | 'failed: …' | 'suppressed: …'} zurück."""
    results: dict[str, str] = {}
    targets = [channels.CHANNELS[n] for n in only] if only else channels.active(s)
    for ch in targets:
        if ch.name == "mail" and msg.kind != "test" and _mail_cooldown_active(s, msg.ts):
            _hold_mail(msg)
            repo_notify_log.insert("mail", "suppressed", msg.incident_id,
                                   f"Cooldown, wird nachgeholt: {msg.title}"[:300])
            results["mail"] = "suppressed: Cooldown"
            continue
        try:
            ch.send(s, msg)
        except Exception as e:  # noqa: BLE001 - jeder Kanal darf einzeln scheitern
            detail = f"{type(e).__name__}: {e}"[:300]
            repo_notify_log.insert(ch.name, "failed", msg.incident_id, detail)
            results[ch.name] = f"failed: {detail}"
            log.warning("Benachrichtigung über %s fehlgeschlagen: %s", ch.label, detail)
            if msg.kind != "test":
                try:
                    core_events.emit("system", "warning", "notify_failed",
                                     f"Benachrichtigung über {ch.label} fehlgeschlagen: {e}"[:300],
                                     cooldown_key=ch.name, cooldown=FAIL_EVENT_COOLDOWN)
                except Exception:
                    log.exception("notify_failed konnte nicht gemeldet werden")
            continue
        if ch.name == "mail" and msg.kind != "test":
            repo_settings.set("mail_last_instant_ts", msg.ts)
        repo_notify_log.insert(ch.name, "sent", msg.incident_id, msg.title[:300])
        results[ch.name] = "sent"
    return results


DISPATCHER = Dispatcher()


def reset() -> None:
    """Für Tests: Zustand und Queue leeren."""
    global DISPATCHER
    DISPATCHER = Dispatcher()
    _drain()
    with _mail_lock:
        _mail_held.clear()


def status() -> dict:
    s = settings.get_all(mask_secrets=False)
    d = DISPATCHER
    return {"pending": sum(max(1, len(i.events)) for i in d.pending) + len(d.held),
            "quiet_now": policy.in_quiet_hours(s), "last_flush_ts": d.last_flush_ts or None,
            "open_incidents_notified": sorted(d.notified)}


@register_loop("notify_dispatch")
async def dispatch_loop() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        await asyncio.to_thread(DISPATCHER.step)
