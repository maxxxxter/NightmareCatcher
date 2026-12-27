"""Periodischer Mail-Bericht (aus v1.4 übernommen). Sofort-Meldungen per Mail laufen
seit 2.0 über den Dispatcher (Kanal "mail", Schalter mail_instant_alerts)."""
from __future__ import annotations

import asyncio
import logging
import time

from nc.core.registry import register_loop
from nc.db import repo_events, repo_notify_log, repo_settings
from nc.notify import mailer
from nc.settings import store as settings

log = logging.getLogger("nc.notify.mail")


def mail_ready(s: dict) -> bool:
    return bool(s["mail_enabled"] and s["mail_to"] and s["mail_smtp_host"])


def report_due(s: dict, now: float) -> bool:
    interval = max(1, float(s["mail_report_interval_hours"])) * 3600
    last = repo_settings.get("mail_last_report_ts", 0) or 0
    return now - last >= interval


def send_report(s: dict, now: float) -> None:
    interval = max(1, float(s["mail_report_interval_hours"])) * 3600
    last = repo_settings.get("mail_last_report_ts", 0) or 0
    since = last if last else now - interval
    # Nach id statt Zeitstempel, damit nachgelieferte Agent-Meldungen mitkommen.
    last_id = repo_settings.get("mail_last_report_event_id")
    max_id = repo_events.max_id()
    events = (repo_events.since(since, live_only=True) if last_id is None
              else repo_events.after_id(int(last_id), live_only=True))
    # Übernommene Historie eines anderen PCs (P14) gehört nicht in den Bericht.
    events = [e for e in events if e["id"] <= max_id and not e.get("imported")]
    subject, body = mailer.build_report(events, since_ts=since, now_ts=now)
    try:
        mailer.send_mail(s, subject, body)
        repo_settings.set("mail_last_report_ts", now)
        repo_settings.set("mail_last_report_event_id", max_id)
        repo_notify_log.insert("mail", "sent", detail=f"Bericht, {len(events)} Ereignisse")
        log.info("Mail-Bericht an %s versendet (%d Ereignisse)", s["mail_to"], len(events))
    except Exception as e:  # noqa: BLE001
        repo_notify_log.insert("mail", "failed", detail=f"Bericht: {e}"[:300])
        log.warning("Mail-Versand fehlgeschlagen: %s", e)


@register_loop("mail_report")
async def mail_report_loop() -> None:
    """Bericht über alle Auffälligkeiten im eingestellten Intervall."""
    while True:
        await asyncio.sleep(60)
        s = settings.get_all(mask_secrets=False)
        now = time.time()
        if mail_ready(s) and report_due(s, now):
            await asyncio.to_thread(send_report, s, now)
