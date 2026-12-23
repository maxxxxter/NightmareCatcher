"""Versand je Kanal. Alle Funktionen sind synchron (vom Aufrufer in einen Thread legen).

Jeder Kanal hat
- configured(s) -> bool   eingeschaltet und vollständig eingerichtet,
- send(s, msg)            versendet oder wirft eine Exception mit lesbarer Meldung.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from ncommon.version import APP_VERSION

from nc.notify import mailer

TIMEOUT = 15.0
TELEGRAM_API = "https://api.telegram.org"   # Tests setzen eine lokale Attrappe ein
USER_AGENT = f"NightmareCatcher/{APP_VERSION}"


@dataclass
class Message:
    title: str
    body: str
    severity: str = "warning"                  # info | warning | critical
    kind: str = "events"                       # events | incident | resolved | quiet_summary | test
    incident_id: int | None = None
    events: list[dict] = field(default_factory=list)
    ts: float = field(default_factory=time.time)
    url: str | None = None                     # Link aufs Dashboard (notify_dashboard_url), steht auch im Text

    @property
    def text(self) -> str:
        return f"{self.title}\n\n{self.body}" if self.body else self.title


NTFY_PRIORITY = {"critical": 5, "warning": 4, "info": 3}
NTFY_TAGS = {"critical": ["rotating_light"], "warning": ["warning"], "info": ["information_source"]}
GOTIFY_PRIORITY = {"critical": 8, "warning": 5, "info": 2}
TELEGRAM_MAX = 4000


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=False)


def _check(r: httpx.Response, name: str) -> None:
    if r.status_code >= 300:
        # Nur der Status: der Antworttext fremder Server kann Tokens oder beliebigen Inhalt
        # enthalten und landet sonst im Versandprotokoll und in der Oberfläche.
        raise RuntimeError(f"{name} antwortet mit HTTP {r.status_code}")


# --- ntfy --------------------------------------------------------------------

def ntfy_configured(s: dict) -> bool:
    return bool(s["notify_ntfy_enabled"] and s["notify_ntfy_url"] and s["notify_ntfy_topic"])


def ntfy_send(s: dict, msg: Message) -> None:
    """JSON-Veröffentlichung an die Server-Wurzel (Umlaute im Titel ohne Header-Kodierung)."""
    headers = {}
    if s["notify_ntfy_token"]:
        headers["Authorization"] = f"Bearer {s['notify_ntfy_token']}"
    payload = {"topic": s["notify_ntfy_topic"], "title": msg.title, "message": msg.body or msg.title,
               "priority": NTFY_PRIORITY.get(msg.severity, 3), "tags": NTFY_TAGS.get(msg.severity, [])}
    if msg.url:
        payload["click"] = msg.url             # Tippen auf die Meldung öffnet das Dashboard
    with _client() as c:
        _check(c.post(s["notify_ntfy_url"].rstrip("/") + "/", json=payload, headers=headers), "ntfy")


# --- Telegram ----------------------------------------------------------------

def telegram_configured(s: dict) -> bool:
    return bool(s["notify_telegram_enabled"] and s["notify_telegram_bot_token"] and s["notify_telegram_chat_id"])


def telegram_send(s: dict, msg: Message) -> None:
    text = msg.text
    if len(text) > TELEGRAM_MAX:
        text = text[:TELEGRAM_MAX - 20] + "\n… (gekürzt)"
    url = f"{TELEGRAM_API}/bot{s['notify_telegram_bot_token']}/sendMessage"
    payload = {"chat_id": s["notify_telegram_chat_id"], "text": text, "disable_web_page_preview": True,
               "disable_notification": msg.severity == "info"}
    with _client() as c:
        r = c.post(url, json=payload)
    if r.status_code >= 300:
        # Die URL enthält den Bot-Token: nicht in die Fehlermeldung übernehmen.
        try:
            desc = r.json().get("description", "")
        except ValueError:
            desc = ""
        raise RuntimeError(f"Telegram antwortet mit HTTP {r.status_code} {desc}".strip())


# --- Gotify ------------------------------------------------------------------

def gotify_configured(s: dict) -> bool:
    return bool(s["notify_gotify_enabled"] and s["notify_gotify_url"] and s["notify_gotify_token"])


def gotify_send(s: dict, msg: Message) -> None:
    payload = {"title": msg.title, "message": msg.body or msg.title,
               "priority": GOTIFY_PRIORITY.get(msg.severity, 5)}
    if msg.url:
        payload["extras"] = {"client::notification": {"click": {"url": msg.url}}}
    with _client() as c:
        _check(c.post(s["notify_gotify_url"].rstrip("/") + "/message", json=payload,
                      headers={"X-Gotify-Key": s["notify_gotify_token"]}), "Gotify")


# --- generischer Webhook -----------------------------------------------------

def webhook_configured(s: dict) -> bool:
    return bool(s["notify_webhook_enabled"] and s["notify_webhook_url"])


def webhook_payload(msg: Message) -> dict:
    """Aufbau wie der Webhook des Speed-Monitors (title, message, level, content, source),
    dazu 'text' für Slack/Mattermost und Details zu Störung und Ereignissen."""
    return {
        "title": msg.title, "message": msg.body, "level": msg.severity, "content": msg.text, "text": msg.text,
        "source": "nightmarecatcher", "kind": msg.kind, "incident_id": msg.incident_id, "ts": msg.ts,
        "url": msg.url,
        "events": [{k: e.get(k) for k in ("id", "ts", "severity", "category", "device_name", "floor", "message")}
                   for e in msg.events[:50]],
    }


def webhook_send(s: dict, msg: Message) -> None:
    with _client() as c:
        _check(c.post(s["notify_webhook_url"], json=webhook_payload(msg)), "Webhook")


# --- Mail (Sofort-Meldung) ---------------------------------------------------

def mail_configured(s: dict) -> bool:
    return bool(s["mail_enabled"] and s["mail_instant_alerts"] and s["mail_to"] and s["mail_smtp_host"])


def mail_send(s: dict, msg: Message) -> None:
    body = msg.body or msg.title
    if not msg.url:
        body += "\n\nWeitere Details im Dashboard der NightmareCatcher."
    mailer.send_mail(s, f"NightmareCatcher: {msg.title}", body)


# --- MQTT --------------------------------------------------------------------

def mqtt_configured(s: dict) -> bool:
    return bool(s["mqtt_enabled"] and s["mqtt_host"])


def mqtt_send(s: dict, msg: Message) -> None:
    from nc.notify import mqtt
    mqtt.publish_notification(s, msg)


@dataclass(frozen=True)
class Channel:
    name: str
    label: str
    configured: Callable[[dict], bool]
    send: Callable[[dict, Message], None]


CHANNELS: dict[str, Channel] = {c.name: c for c in (
    Channel("ntfy", "ntfy", ntfy_configured, ntfy_send),
    Channel("telegram", "Telegram", telegram_configured, telegram_send),
    Channel("gotify", "Gotify", gotify_configured, gotify_send),
    Channel("webhook", "Webhook", webhook_configured, webhook_send),
    Channel("mail", "E-Mail", mail_configured, mail_send),
    Channel("mqtt", "MQTT", mqtt_configured, mqtt_send),
)}


def active(s: dict) -> list[Channel]:
    return [c for c in CHANNELS.values() if c.configured(s)]
