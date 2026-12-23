"""Mail-Bericht und Sofort-Alarm aus v1.4. Paket P5 ersetzt das durch die neuen Kanäle."""
from __future__ import annotations

import asyncio
import logging
import time

from nc.core.registry import register_loop
from nc.db import repo_events, repo_notify_log, repo_settings
from nc.notify import mailer
from nc.settings import store as settings

log = logging.getLogger("nc.notify.mail")


def _mail_ready(s: dict) -> bool:
    return bool(s["mail_enabled"] and s["mail_to"] and s["mail_smtp_host"])


@register_loop("mail_report")
async def mail_report_loop() -> None:
    """Bericht über alle Auffälligkeiten im eingestellten Intervall."""
    while True:
        await asyncio.sleep(60)
        s = settings.get_all(mask_secrets=False)
        if not _mail_ready(s):
            continue
        interval = max(1, float(s["mail_report_interval_hours"])) * 3600
        last = repo_settings.get("mail_last_report_ts", 0) or 0
        now = time.time()
        if now - last < interval:
            continue
        since = last if last else now - interval
        # Nach id statt Zeitstempel, damit nachgelieferte Agent-Meldungen mitkommen.
        last_id = repo_settings.get("mail_last_report_event_id")
        max_id = repo_events.max_id()
        events = repo_events.since(since) if last_id is None else repo_events.after_id(int(last_id))
        events = [e for e in events if e["id"] <= max_id]
        subject, body = mailer.build_report(events, since_ts=since, now_ts=now)
        try:
            await asyncio.to_thread(mailer.send_mail, s, subject, body)
            repo_settings.set("mail_last_report_ts", now)
            repo_settings.set("mail_last_report_event_id", max_id)
            repo_notify_log.insert("mail", "sent", detail=f"Bericht, {len(events)} Ereignisse")
            log.info("Mail-Bericht an %s versendet (%d Ereignisse)", s["mail_to"], len(events))
        except Exception as e:  # noqa: BLE001
            repo_notify_log.insert("mail", "failed", detail=str(e)[:300])
            log.warning("Mail-Versand fehlgeschlagen: %s", e)


@register_loop("mail_instant")
async def instant_alert_loop() -> None:
    """Sofort-Mail bei neuen kritischen Ereignissen, mit Cooldown."""
    last_id = repo_events.max_id()
    while True:
        await asyncio.sleep(20)
        s = settings.get_all(mask_secrets=False)
        now = time.time()
        if not (s["mail_instant_alerts"] and _mail_ready(s)):
            last_id = repo_events.max_id()
            continue
        cooldown = max(1, s["mail_instant_cooldown_minutes"]) * 60
        last_sent = repo_settings.get("mail_last_instant_ts", 0) or 0
        new_events = repo_events.after_id(last_id)
        if new_events:
            last_id = max(e["id"] for e in new_events)
        criticals = [e for e in new_events if e["severity"] == "critical" and e["category"] != "user_marker"]
        if not criticals or now - last_sent < cooldown:
            continue
        lines = [f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e['message']}" for e in criticals[-15:]]
        subject = f"NightmareCatcher: {len(criticals)} kritische(s) Ereignis(se)"
        body = "Sofort-Alarm - kritische Ereignisse im Heimnetz:\n\n" + "\n".join(lines) + "\n\nWeitere Details im Dashboard."
        try:
            await asyncio.to_thread(mailer.send_mail, s, subject, body)
            repo_settings.set("mail_last_instant_ts", now)
            repo_notify_log.insert("mail", "sent", detail=f"Sofort-Alarm, {len(criticals)} kritisch")
            log.info("Sofort-Alarm an %s versendet (%d kritische Ereignisse)", s["mail_to"], len(criticals))
        except Exception as e:  # noqa: BLE001
            repo_notify_log.insert("mail", "failed", detail=str(e)[:300])
            log.warning("Sofort-Alarm fehlgeschlagen: %s", e)
