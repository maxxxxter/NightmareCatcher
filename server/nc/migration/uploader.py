"""Einmaliges Hochladen der Historie zum neuen Heimnetz-Server (P14).

Ablauf eines Versuchs (:func:`run_once`):

1. Beim Server nachfragen, was er von diesem PC schon hat
   (``GET /api/v2/migration/history?source=<Geräte-ID>``).
2. Je Tabelle (Reihenfolge ``nc.migration.tables.TABLES``) ab der dort gemeldeten
   Marke stapelweise hochladen (``POST /api/v2/migration/history/batch``), bis zum
   Stand beim Rollenwechsel (``role_state.upload_upto``).
3. Abschluss melden (``POST /api/v2/migration/history/finish``).

Bricht ein Versuch ab (Netz, Server aus), macht der nächste dort weiter, wo der
Server zuletzt etwas übernommen hat. Die lokale Datenbank bleibt unverändert.
Authentifizierung wie beim Agenten: Header ``X-Agent-Token``.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from nc.core import role
from nc.migration import exporter
from nc.migration.tables import TABLES

log = logging.getLogger("nc.migration.upload")

STATUS_PATH = "/api/v2/migration/history"
BATCH_PATH = "/api/v2/migration/history/batch"
FINISH_PATH = "/api/v2/migration/history/finish"
TIMEOUT_S = 30.0


class UploadError(Exception):
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent   # True: Wiederholen hilft nicht ohne Eingriff (Token, Rolle des Ziels)


class HttpTransport:
    """Spricht den Server per HTTP an (httpx, synchron)."""

    def __init__(self, base_url: str, agent_token: str = "", client=None):
        import httpx
        self.base = base_url.rstrip("/")
        self.headers = {"X-Agent-Token": agent_token} if agent_token else {}
        self._own = client is None
        self.client = client or httpx.Client(timeout=TIMEOUT_S, trust_env=False)

    def close(self) -> None:
        if self._own:
            self.client.close()

    def _check(self, resp) -> dict:
        if resp.status_code == 401:
            raise UploadError("Der Server hat das Agent-Token abgelehnt. Bitte neu koppeln.", permanent=True)
        if resp.status_code == 409:
            raise UploadError("Unter dieser Adresse läuft NightmareCatcher ohne Server-Modul. "
                              "Am Ziel-PC zuerst das Server-Modul einschalten.", permanent=True)
        if resp.status_code == 404:
            raise UploadError("Der Server kennt das Hochladen der Historie nicht (ältere Version?).",
                              permanent=True)
        if resp.status_code == 429:
            raise UploadError("Der Server bremst gerade (zu viele Anfragen). Neuer Versuch später.")
        if resp.status_code >= 400:
            raise UploadError(f"Server antwortet mit Fehler {resp.status_code}.")
        try:
            return resp.json()
        except ValueError as e:
            raise UploadError("Unerwartete Antwort des Servers (kein JSON).") from e

    def _call(self, method: str, path: str, **kw) -> dict:
        import httpx
        try:
            resp = self.client.request(method, self.base + path, headers=self.headers, **kw)
        except httpx.HTTPError as e:
            raise UploadError(f"Server nicht erreichbar: {type(e).__name__}") from e
        return self._check(resp)

    def status(self, source_id: str) -> dict:
        return self._call("GET", STATUS_PATH, params={"source": source_id})

    def batch(self, payload: dict) -> dict:
        return self._call("POST", BATCH_PATH, json=payload)

    def finish(self, payload: dict) -> dict:
        return self._call("POST", FINISH_PATH, json=payload)


def source_identity() -> tuple[str, str]:
    """(feste Geräte-ID, Anzeigename) dieses PCs."""
    from ncommon.measure import device_id as device_id_mod

    from nc.collectors import local_measure
    from nc.settings import store
    return device_id_mod.device_id(), local_measure.device_name(store.get_all(mask_secrets=False))


def run_once(transport=None, stop: Optional[Callable[[], bool]] = None,
             on_progress: Optional[Callable[[dict], None]] = None) -> dict:
    """Ein vollständiger Upload-Versuch. Gibt den Fortschritt je Tabelle zurück.
    Wirft :class:`UploadError` bei Abbruch."""
    up = role.upstream()
    if up is None:
        raise UploadError("Dieser PC ist nicht Agent eines anderen Servers.", permanent=True)
    own = transport is None
    transport = transport or HttpTransport(up["url"], up["agent_token"])
    source_id, source_name = source_identity()
    progress: dict[str, dict] = {}
    try:
        remote = transport.status(source_id).get("tables") or {}
        snapshot = role.get("upload_upto") or {}
        for spec in TABLES:
            info = remote.get(spec.name) or {}
            after = int(info.get("last_rowid") or 0)
            restart = False
            if spec.always_full:
                after = 0                      # Bestand, Störungsfälle: immer ganz (klein, wiederholbar)
            elif exporter.rowids_reused(spec, after, info.get("last_ts")):
                after, restart = 0, True       # rowids neu vergeben: Tabelle von vorn
            upto = int(snapshot[spec.name]) if spec.name in snapshot else exporter.max_rowid(spec)
            p = {"total": exporter.count_between(spec, 0, upto), "sent": 0, "imported": 0, "skipped": 0,
                 "remaining": exporter.count_between(spec, after, upto)}
            progress[spec.name] = p
            while after < upto:
                if stop and stop():
                    raise UploadError("Hochladen unterbrochen.")
                rows = exporter.read_batch(spec, after, upto_rowid=upto)
                if not rows:
                    break
                payload = {"source": source_id, "source_name": source_name, "table": spec.name, "rows": rows}
                if restart:
                    payload["restart"] = True
                    restart = False
                res = transport.batch(payload)
                new_after = int(res.get("last_rowid") or 0)
                if new_after < rows[-1]["_rowid"]:
                    raise UploadError("Server hat den Stapel nicht vollständig bestätigt.")
                after = new_after
                p["sent"] += len(rows)
                p["imported"] += int(res.get("imported") or 0)
                p["skipped"] += int(res.get("skipped") or 0)
                p["remaining"] = exporter.count_between(spec, after, upto)
                if on_progress:
                    on_progress(progress)
        transport.finish({"source": source_id, "source_name": source_name})
        return progress
    finally:
        if own:
            transport.close()


def capture_snapshot() -> dict:
    return {t.name: exporter.max_rowid(t) for t in TABLES}


def attempt(cancelled: Optional[Callable[[], bool]] = None) -> bool:
    """Ein Versuch mit Zustandspflege in ``role_state``. True = fertig.
    ``cancelled``: liefert True, wenn der Versuch abbrechen soll (Beenden der App).

    Der Versuch gehört zur Upload-Sitzung beim Start (``upload_session``, neu bei jedem
    Wechsel des Ziels oder der Rolle). Wechselt sie unterwegs, bricht er ab und schreibt
    weder Fortschritt noch Ergebnis, damit er den Zustand des neuen Ziels nicht überschreibt."""
    session = role.get("upload_session")
    if role.get("upload_state") != "pending":
        return False

    def current() -> bool:
        return role.is_agent() and role.get("upload_session") == session

    attempts = int(role.get("upload_attempts") or 0) + 1
    changes: dict = {"upload_state": "running", "upload_attempts": attempts, "upload_error": None}
    if role.get("upload_upto") is None:
        # Stand für diese Upload-Sitzung erst jetzt festhalten: Die eigenen Erzeuger
        # (Messung, UniFi …) ruhen bereits (history_upload wartet darauf), also fehlt
        # keine Zeile, die noch kurz nach dem Wechsel gespeichert wurde.
        changes["upload_upto"] = capture_snapshot()
    role.set_values(**changes)

    def save_progress(p: dict) -> None:
        if current():
            role.set_values(upload_progress=p)

    try:
        progress = run_once(stop=lambda: (not current()) or bool(cancelled and cancelled()),
                            on_progress=save_progress)
    except UploadError as e:
        if current():
            role.set_values(upload_state="failed" if e.permanent else "pending", upload_error=str(e))
        log.warning("Hochladen der Historie fehlgeschlagen (Versuch %d): %s", attempts, e)
        return False
    except Exception as e:  # noqa: BLE001 - unerwartet: später erneut versuchen
        if current():
            role.set_values(upload_state="pending", upload_error=f"{type(e).__name__}: {e}")
        log.exception("Hochladen der Historie fehlgeschlagen")
        return False
    if not current():
        return False
    role.set_values(upload_state="done", upload_progress=progress, upload_finished_ts=time.time(),
                    upload_error=None)
    log.info("Historie zum Server hochgeladen: %s",
             ", ".join(f"{t} {p['imported']}" for t, p in progress.items() if p["sent"]))
    return True
