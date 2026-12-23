"""Endpunkte der Benachrichtigungen (P5). Alle nur für Admins (wie die Einstellungen).

- GET  /api/v2/notify/status          Kanäle (eingerichtet, letzter Versand/Fehler), Ruhezeit, MQTT
- GET  /api/v2/notify/log?limit=&channel=   Versandprotokoll (notify_log)
- POST /api/v2/notify/test            {"channel": "ntfy", ...ungespeicherte Einstellungen}
- POST /api/v2/notify/mqtt/publish    Zustand und Discovery sofort an den Broker
"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Body, Depends, Query

from nc.api.models import ResultOut
from nc.core import auth
from nc.core.registry import register_router
from nc.db import repo_notify_log
from nc.notify import channels, dispatcher, mqtt, policy
from nc.notify.channels import Message
from nc.settings import schema
from nc.settings import store as settings

router = APIRouter(tags=["notify"], dependencies=[Depends(auth.require_admin)])
register_router(router)

# Zieladresse je Kanal: Wird sie im Test geändert, darf das gespeicherte Geheimnis
# nicht mitgeschickt werden (sonst ließe sich der Token an einen fremden Server leiten).
TARGET_KEYS = {
    "ntfy": (("notify_ntfy_url",), "notify_ntfy_token"),
    "telegram": ((), "notify_telegram_bot_token"),
    "gotify": (("notify_gotify_url",), "notify_gotify_token"),
    "webhook": ((), None),
    "mail": (("mail_smtp_host", "mail_username", "mail_smtp_port"), "mail_password"),
    "mqtt": (("mqtt_host", "mqtt_username", "mqtt_port"), "mqtt_password"),
}
# Schalter, die beim Test nicht von an auf aus gehen dürfen, solange das gespeicherte
# Geheimnis mitgeschickt wird (sonst ginge es im Klartext über die Leitung).
SECURITY_FLAGS = {"mail": ("mail_use_tls",)}
# Für den Test genügt "eingerichtet"; der Ein-Schalter muss noch nicht gespeichert sein.
ENABLE_KEYS = {"ntfy": "notify_ntfy_enabled", "telegram": "notify_telegram_enabled",
               "gotify": "notify_gotify_enabled", "webhook": "notify_webhook_enabled",
               "mail": "mail_instant_alerts", "mqtt": "mqtt_enabled"}


def _merged(payload: dict, channel: str) -> dict:
    saved = settings.get_all(mask_secrets=False)
    s = dict(saved)
    for key, value in payload.items():
        if key in schema.BY_KEY and value not in (None, ""):
            try:
                s[key] = schema.coerce(key, value)
            except Exception:  # noqa: BLE001 - ungültige Testwerte ignorieren
                pass
    targets, secret = TARGET_KEYS[channel]
    downgraded = any(saved[k] and not s[k] for k in SECURITY_FLAGS.get(channel, ()))
    if secret and not payload.get(secret) and (downgraded or any(s[k] != saved[k] for k in targets)):
        s[secret] = ""
    s[ENABLE_KEYS[channel]] = True
    if channel == "mail":
        s["mail_enabled"] = True
    return s


@router.get("/api/v2/notify/status")
def notify_status() -> dict:
    s = settings.get_all(mask_secrets=False)
    out = []
    for ch in channels.CHANNELS.values():
        entries = repo_notify_log.recent(20, ch.name)
        last_sent = next((e["ts"] for e in entries if e["status"] == "sent"), None)
        last_fail = next((e for e in entries if e["status"] == "failed"), None)
        out.append({"channel": ch.name, "label": ch.label, "configured": ch.configured(s),
                    "last_sent_ts": last_sent,
                    "last_error": last_fail["detail"] if last_fail and (last_sent or 0) < last_fail["ts"] else None,
                    "last_error_ts": last_fail["ts"] if last_fail else None})
    return {"channels": out, "min_severity": s["notify_min_severity"],
            "bundle_minutes": s["notify_bundle_minutes"],
            "quiet_hours": {"start": s["notify_quiet_hours_start"], "end": s["notify_quiet_hours_end"],
                            "valid": policy.parse_hhmm(s["notify_quiet_hours_start"]) is not None
                            and policy.parse_hhmm(s["notify_quiet_hours_end"]) is not None,
                            "active_now": policy.in_quiet_hours(s),
                            "critical_passes": bool(s["notify_quiet_critical"])},
            "dashboard_url": dispatcher.dashboard_link(s),
            "dispatcher": dispatcher.status(), "mqtt": mqtt.status(), "ts": time.time()}


@router.get("/api/v2/notify/log")
def notify_log(limit: int = Query(100, ge=1, le=1000), channel: str | None = None) -> list[dict]:
    return repo_notify_log.recent(limit, channel)


@router.post("/api/v2/notify/test", response_model=ResultOut)
async def notify_test(payload: dict = Body(...)) -> ResultOut:
    channel = str(payload.get("channel") or "")
    if channel not in channels.CHANNELS:
        return ResultOut(success=False, message=f"Unbekannter Kanal. Erlaubt: {', '.join(channels.CHANNELS)}")
    s = _merged(payload, channel)
    ch = channels.CHANNELS[channel]
    if not ch.configured(s):
        return ResultOut(success=False, message=f"{ch.label} ist nicht vollständig eingerichtet.")
    msg = Message(title="Test-Benachrichtigung",
                  body="Diese Nachricht bestätigt, dass die Benachrichtigungen der NightmareCatcher "
                       "über diesen Kanal ankommen.", severity="info", kind="test",
                  url=dispatcher.dashboard_link(s))
    if msg.url:
        msg.body += f"\n\nDashboard: {msg.url}"
    result = (await asyncio.to_thread(dispatcher.deliver, s, msg, [channel]))[channel]
    if result == "sent":
        return ResultOut(success=True, message=f"Test über {ch.label} versendet.")
    return ResultOut(success=False, message=f"Versand über {ch.label} fehlgeschlagen: "
                                            f"{result.split(': ', 1)[-1]}")


@router.post("/api/v2/notify/mqtt/publish", response_model=ResultOut)
async def mqtt_publish(payload: dict = Body(default={})) -> ResultOut:
    s = _merged(payload, "mqtt")
    if not channels.mqtt_configured(s):
        return ResultOut(success=False, message="MQTT-Broker fehlt.")
    try:
        state = await asyncio.to_thread(mqtt.publish_state, s, True)
    except mqtt.MqttError as e:
        return ResultOut(success=False, message=str(e))
    return ResultOut(success=True, message=f"Zustand '{state['status']}' an {s['mqtt_host']} veröffentlicht.")
