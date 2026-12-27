"""Schema aller Einstellungen: Typ, Empfehlung (Default), Gruppe, Geheimnis, Schwellwert.

Einzige Quelle für Server, Einstellungen-Seite (GET /api/v2/admin/settings/schema)
und Typprüfung. Neue Schlüssel nur hier ergänzen (Änderungswunsch Basis).

- secret:    wird in Antworten nur als true/false gezeigt; leere Eingabe behält den Wert
- threshold: darf beim ersten Start mit einer Bestands-DB weiter der Empfehlung folgen
- choices:   erlaubte Werte (für str)
- advanced:  in der Oberfläche unter "Erweitert"
- min/max:   Grenzen für int/float
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class Setting:
    key: str
    type: str                    # bool | int | float | str | list | dict
    default: Any
    group: str
    label: str
    secret: bool = False
    threshold: bool = False
    advanced: bool = False
    choices: Optional[tuple] = None
    min: Optional[float] = None
    max: Optional[float] = None
    unit: Optional[str] = None
    help: Optional[str] = None

    def describe(self) -> dict:
        d = asdict(self)
        if self.choices is not None:
            d["choices"] = list(self.choices)
        if self.secret:
            d["default"] = False
        return d


GROUPS = {
    "general": "Allgemein",
    "server": "Server-Modul",
    "unifi": "UniFi-Controller",
    "monitor": "Überwachung",
    "ping": "Dauerping",
    "watch": "Geräte-Wächter",
    "agents": "Agenten",
    "local": "Messung an diesem PC",
    "wifi": "WLAN",
    "lan": "LAN und Switches",
    "gateway": "Gateway",
    "bridge": "Speed-Monitor",
    "notify": "Benachrichtigungen",
    "mail": "E-Mail",
    "mqtt": "MQTT / Home Assistant",
    "security": "Sicherheit",
}

THEMES = ("unifi", "hell", "radler")
UI_OPEN_MODES = ("window", "browser")   # P15: eigenes Fenster oder Browser
SEVERITY_CHOICES = ("info", "warning", "critical")


def S(key, type_, default, group, label, **kw) -> Setting:  # noqa: N802 - kurze Tabelle
    return Setting(key=key, type=type_, default=default, group=group, label=label, **kw)


SETTINGS: list[Setting] = [
    # Allgemein
    S("theme", "str", "unifi", "general", "Farbschema", choices=THEMES),
    S("ui_open_mode", "str", "window", "general", "Oberfläche öffnen in", choices=UI_OPEN_MODES,
      help="Eigenes Fenster (WebView2) oder Standard-Browser. Fehlt die WebView2-Laufzeit, öffnet "
           "sich der Browser. Gilt beim nächsten Öffnen über das Tray-Symbol."),
    S("correlation_window_seconds", "int", 30, "general", "Korrelationsfenster", threshold=True,
      advanced=True, min=5, max=600, unit="s"),
    S("event_cooldown_seconds", "int", 300, "general", "Wiederholungssperre für Ereignisse", threshold=True,
      advanced=True, min=10, max=86400, unit="s"),
    S("diagnosis_min_confidence", "float", 0.4, "general", "Störungsfall ab Sicherheit", threshold=True,
      advanced=True, min=0.1, max=1.0,
      help="Ab dieser Sicherheit (0,1-1,0) öffnet die Diagnose einen Störungsfall; höher = weniger, "
           "aber sicherere Fälle"),
    S("incident_close_after_seconds", "int", 600, "general", "Störungsfall schließen nach", threshold=True,
      advanced=True, min=60, max=86400, unit="s",
      help="So lange muss der Befund verschwunden sein, bis ein Störungsfall als behoben gilt"),

    # Server-Modul (P11, Konzept 2.1): ab Werk aus = Stufe 1 (nur dieser PC)
    S("server_module_enabled", "bool", False, "server", "Dieses Gerät ist der Heimnetz-Server",
      help="Aus: NightmareCatcher läuft nur an diesem PC (127.0.0.1). An: offen im Heimnetz, nimmt Agenten "
           "anderer PCs an und ist vom Handy erreichbar. Danach ein Admin-Passwort vergeben. Der Server "
           "bindet nach dem Speichern von selbst neu."),

    # UniFi
    S("unifi_enabled", "bool", True, "unifi", "UniFi-Anbindung aktiv"),
    S("unifi_controller_url", "str", "", "unifi", "Controller-URL"),
    S("unifi_username", "str", "", "unifi", "Nutzername (Nur-Lese-Konto)"),
    S("unifi_password", "str", "", "unifi", "Passwort", secret=True),
    S("unifi_api_key", "str", "", "unifi", "API-Key (Integration API)", secret=True,
      help="UniFi Network → Einstellungen → Integrationen → API-Key"),
    S("unifi_site", "str", "default", "unifi", "Site"),
    S("unifi_verify_ssl", "bool", False, "unifi", "Zertifikat prüfen", advanced=True),
    S("unifi_poll_interval_seconds", "int", 30, "unifi", "Abfrage-Intervall", threshold=True, advanced=True,
      min=10, max=600, unit="s"),

    # Überwachungs-Schalter
    S("monitor_agents", "bool", True, "monitor", "Agenten-Messungen"),
    S("monitor_ping", "bool", True, "monitor", "Dauerping Gateway/Internet"),
    S("monitor_watch", "bool", True, "monitor", "Geräte-Wächter"),
    S("monitor_ports", "bool", True, "monitor", "Switch-Ports und Geräte-Status"),
    S("monitor_wifi", "bool", True, "monitor", "WLAN"),
    S("monitor_gateway", "bool", True, "monitor", "Gateway-Last"),
    S("monitor_wan", "bool", True, "monitor", "Internet-Kontext"),
    S("monitor_controller_logs", "bool", True, "monitor", "Controller-Log und Alarme"),
    S("monitor_new_devices", "bool", True, "monitor", "Neue Geräte im Netz melden"),
    S("monitor_lan_throughput", "bool", True, "monitor", "Interner Durchsatz (Tachos)"),

    # Agenten
    S("loss_percent_warn", "float", 1.0, "agents", "Paketverlust Warnung", threshold=True, advanced=True,
      min=0, max=100, unit="%"),
    S("loss_percent_crit", "float", 8.0, "agents", "Paketverlust kritisch", threshold=True, advanced=True,
      min=0, max=100, unit="%"),
    S("jitter_ms_warn", "float", 10.0, "agents", "Jitter Warnung", threshold=True, advanced=True, min=0, unit="ms"),
    S("jitter_ms_crit", "float", 40.0, "agents", "Jitter kritisch", threshold=True, advanced=True, min=0, unit="ms"),
    S("stale_after_seconds", "int", 60, "agents", "Agent gilt als still nach", threshold=True, advanced=True,
      min=10, max=3600, unit="s"),
    S("wifi_rssi_warn_dbm", "int", -70, "agents", "WLAN-Signal Warnung", threshold=True, advanced=True,
      min=-100, max=0, unit="dBm"),
    S("wifi_rssi_crit_dbm", "int", -80, "agents", "WLAN-Signal kritisch", threshold=True, advanced=True,
      min=-100, max=0, unit="dBm"),
    S("traceroute_auto", "bool", True, "agents", "Traceroute bei Auffälligkeit"),
    # Kopplung und Vorgaben für gekoppelte Agenten (P13): Agenten werten nicht selbst aus,
    # Takt, Ziele und Schwellen kommen vom Server (GET /api/v2/agent/config).
    S("agent_mdns_enabled", "bool", True, "agents", "Im Heimnetz auffindbar (mDNS)",
      help="Mit Server-Modul meldet sich der Server per mDNS im Heimnetz, damit Agenten ihn beim Koppeln "
           "von selbst finden. Aus: Agenten brauchen die Adresse."),
    S("agent_report_interval_seconds", "int", 10, "agents", "Mess-Takt der Agenten", threshold=True,
      advanced=True, min=5, max=300, unit="s"),
    S("agent_ping_count", "int", 8, "agents", "Pings je Ziel (Agenten)", advanced=True, min=3, max=30),

    # Messung an diesem PC (P12): derselbe Messkern wie im Agenten, im Server-Prozess.
    # Läuft lokal (Stufe 1) und mit Server-Modul (Stufe 2). Ziele: Gateway und Internet
    # aus "Dauerping", Schwellen und Traceroute-Schalter aus "Agenten".
    S("local_measure_enabled", "bool", True, "local", "Diesen PC mitmessen",
      help="Misst Ping, Jitter, Verlust, WLAN-Werte und bei Auffälligkeiten Traceroute direkt im "
           "NightmareCatcher-Programm, ohne separaten Agenten"),
    S("local_device_name", "str", "", "local", "Gerätename dieses PCs",
      help="leer = Computername"),
    S("local_floor", "str", "", "local", "Etage dieses PCs"),
    S("local_floor_switch", "str", "", "local", "Etagen-Switch (IP, optional)", advanced=True),
    S("local_internet_extra", "str", "", "local", "Weiteres Internet-Ziel", advanced=True,
      help="z. B. 8.8.8.8, zusätzlich zum Internet-Ziel aus 'Dauerping'; leer = nur dieses"),
    S("local_measure_interval_seconds", "int", 10, "local", "Mess-Takt", threshold=True, advanced=True,
      min=5, max=600, unit="s"),
    S("local_ping_count", "int", 8, "local", "Pings je Ziel und Durchlauf", advanced=True, min=2, max=50),

    # LAN
    S("unifi_port_error_delta_warn", "int", 5, "lan", "Port-Fehler je Abfrage", threshold=True, advanced=True,
      min=1),
    S("lan_util_warn_pct", "int", 70, "lan", "Auslastung Uplink/Port Warnung", threshold=True, advanced=True,
      min=1, max=100, unit="%"),
    S("lan_util_crit_pct", "int", 90, "lan", "Auslastung Uplink/Port kritisch", threshold=True, advanced=True,
      min=1, max=100, unit="%"),

    # WLAN
    S("wifi_satisfaction_warn", "int", 70, "wifi", "Zufriedenheit Warnung", threshold=True, advanced=True,
      min=0, max=100, unit="%"),
    S("wifi_satisfaction_crit", "int", 50, "wifi", "Zufriedenheit kritisch", threshold=True, advanced=True,
      min=0, max=100, unit="%"),
    S("wifi_cu_warn", "int", 60, "wifi", "Kanalauslastung Warnung", threshold=True, advanced=True,
      min=0, max=100, unit="%"),
    S("wifi_cu_crit", "int", 85, "wifi", "Kanalauslastung kritisch", threshold=True, advanced=True,
      min=0, max=100, unit="%"),

    # Gateway (inkl. WAN-Grundabfrage)
    S("gw_cpu_warn", "int", 70, "gateway", "CPU Warnung", threshold=True, advanced=True, min=0, max=100, unit="%"),
    S("gw_cpu_crit", "int", 90, "gateway", "CPU kritisch", threshold=True, advanced=True, min=0, max=100, unit="%"),
    S("gw_mem_warn", "int", 85, "gateway", "Speicher Warnung", threshold=True, advanced=True, min=0, max=100,
      unit="%"),
    S("gw_mem_crit", "int", 95, "gateway", "Speicher kritisch", threshold=True, advanced=True, min=0, max=100,
      unit="%"),
    S("gw_temp_warn", "int", 75, "gateway", "Temperatur Warnung", threshold=True, advanced=True, unit="°C"),
    S("gw_temp_crit", "int", 90, "gateway", "Temperatur kritisch", threshold=True, advanced=True, unit="°C"),
    S("wan_latency_ms_warn", "int", 25, "gateway", "WAN-Latenz Warnung", threshold=True, advanced=True,
      min=1, unit="ms"),
    S("wan_latency_ms_crit", "int", 80, "gateway", "WAN-Latenz kritisch", threshold=True, advanced=True,
      min=1, unit="ms"),

    # Dauerping
    S("server_ping_interval_seconds", "int", 2, "ping", "Ping-Takt", threshold=True, advanced=True,
      min=1, max=60, unit="s"),
    S("ping_target_local", "str", "192.168.1.1", "ping", "Ziel Heimnetz (Gateway)"),
    S("ping_target_internet", "str", "1.1.1.1", "ping", "Ziel Internet (Referenz)"),
    S("ping_local_warn_ms", "int", 10, "ping", "Gateway Warnung", threshold=True, advanced=True, min=1, unit="ms"),
    S("ping_local_crit_ms", "int", 50, "ping", "Gateway kritisch", threshold=True, advanced=True, min=1, unit="ms"),
    S("ping_internet_warn_ms", "int", 50, "ping", "Internet Warnung", threshold=True, advanced=True, min=1,
      unit="ms"),
    S("ping_internet_crit_ms", "int", 150, "ping", "Internet kritisch", threshold=True, advanced=True, min=1,
      unit="ms"),

    # Geräte-Wächter: [{"name": "IPTV-Box", "host": "192.168.1.60", "port": null}]
    S("watch_targets", "list", [], "watch", "Überwachte Geräte und Dienste",
      help="port gesetzt: TCP-Dienst-Check, sonst Ping"),
    S("watch_warn_ms", "int", 100, "watch", "Wächter Warnung", threshold=True, advanced=True, min=1, unit="ms"),
    S("watch_crit_ms", "int", 500, "watch", "Wächter kritisch", threshold=True, advanced=True, min=1, unit="ms"),

    # Speed-Monitor-Brücke (P4)
    S("bridge_enabled", "bool", False, "bridge", "Daten vom Speed-Monitor übernehmen"),
    S("bridge_prom_url", "str", "", "bridge", "Prometheus-Adresse des Speed-Monitors",
      help="z. B. http://192.168.1.20:9877/metrics (dort 'Metriken im LAN' einschalten)"),
    S("bridge_poll_seconds", "int", 30, "bridge", "Abruf-Intervall", threshold=True, advanced=True,
      min=10, max=600, unit="s"),
    S("bridge_webhook_token", "str", "", "bridge", "Token für eingehende Webhooks", secret=True),

    # Benachrichtigungen (P5)
    S("notify_min_severity", "str", "critical", "notify", "Benachrichtigen ab", choices=SEVERITY_CHOICES),
    S("notify_bundle_minutes", "int", 5, "notify", "Meldungen bündeln", threshold=True, advanced=True,
      min=0, max=120, unit="min"),
    S("notify_quiet_hours_start", "str", "", "notify", "Ruhezeit ab (HH:MM)"),
    S("notify_quiet_hours_end", "str", "", "notify", "Ruhezeit bis (HH:MM)"),
    S("notify_quiet_critical", "bool", True, "notify", "Kritisches auch in der Ruhezeit melden",
      help="Kritische Meldungen gehen sofort raus, alles andere wird bis zum Ende der Ruhezeit gesammelt"),
    S("notify_dashboard_url", "str", "", "notify", "Dashboard-Adresse für Links",
      help="z. B. http://192.168.1.10:8000 - Nachrichten verlinken dann auf das Dashboard bzw. die Störung; "
           "leer = kein Link"),
    S("notify_ntfy_enabled", "bool", False, "notify", "ntfy"),
    S("notify_ntfy_url", "str", "https://ntfy.sh", "notify", "ntfy-Server"),
    S("notify_ntfy_topic", "str", "", "notify", "ntfy-Thema"),
    S("notify_ntfy_token", "str", "", "notify", "ntfy-Token", secret=True),
    S("notify_telegram_enabled", "bool", False, "notify", "Telegram"),
    S("notify_telegram_bot_token", "str", "", "notify", "Telegram-Bot-Token", secret=True),
    S("notify_telegram_chat_id", "str", "", "notify", "Telegram-Chat-ID"),
    S("notify_gotify_enabled", "bool", False, "notify", "Gotify"),
    S("notify_gotify_url", "str", "", "notify", "Gotify-Server"),
    S("notify_gotify_token", "str", "", "notify", "Gotify-App-Token", secret=True),
    S("notify_webhook_enabled", "bool", False, "notify", "Webhook"),
    S("notify_webhook_url", "str", "", "notify", "Webhook-Adresse"),

    # E-Mail (bestehend)
    S("mail_enabled", "bool", False, "mail", "E-Mail-Berichte"),
    S("mail_smtp_host", "str", "", "mail", "SMTP-Server"),
    S("mail_smtp_port", "int", 587, "mail", "SMTP-Port", min=1, max=65535),
    S("mail_use_tls", "bool", True, "mail", "STARTTLS"),
    S("mail_username", "str", "", "mail", "SMTP-Nutzer"),
    S("mail_password", "str", "", "mail", "SMTP-Passwort", secret=True),
    S("mail_from", "str", "", "mail", "Absender"),
    S("mail_to", "str", "marc@radler.org", "mail", "Empfänger"),
    S("mail_report_interval_hours", "float", 24, "mail", "Bericht alle", min=1, unit="h"),
    S("mail_instant_alerts", "bool", False, "mail", "Sofort-Alarm bei kritischen Ereignissen"),
    S("mail_instant_cooldown_minutes", "int", 15, "mail", "Sofort-Alarm höchstens alle", min=1, unit="min"),

    # MQTT (P5)
    S("mqtt_enabled", "bool", False, "mqtt", "MQTT aktiv"),
    S("mqtt_host", "str", "", "mqtt", "Broker"),
    S("mqtt_port", "int", 1883, "mqtt", "Port", min=1, max=65535),
    S("mqtt_username", "str", "", "mqtt", "Nutzer"),
    S("mqtt_password", "str", "", "mqtt", "Passwort", secret=True),
    S("mqtt_topic_prefix", "str", "nightmarecatcher", "mqtt", "Themen-Präfix"),
    S("mqtt_ha_discovery", "bool", True, "mqtt", "Home-Assistant-Discovery"),
    S("mqtt_interval_seconds", "int", 60, "mqtt", "Zustand senden alle", threshold=True, advanced=True,
      min=10, max=3600, unit="s"),

    # Sicherheit
    S("agent_token", "str", "", "security", "Agent-Token",
      secret=True, help="Ist ein Token gesetzt, nimmt der Server nur Meldungen von Agenten mit diesem Token an."),
]

BY_KEY: dict[str, Setting] = {s.key: s for s in SETTINGS}
DEFAULTS: dict[str, Any] = {s.key: s.default for s in SETTINGS}
SECRET_KEYS = frozenset(s.key for s in SETTINGS if s.secret)
THRESHOLD_KEYS = frozenset(s.key for s in SETTINGS if s.threshold)

# Schlüssel aus v1.x, die es nicht mehr gibt (Speedtest/Speedmeter liegen beim Speed-Monitor).
REMOVED_KEYS = frozenset({"wan_max_mbps", "throughput_poll_seconds", "speedtest_interval_hours",
                          "speedtest_warn_percent"})

_BOOL_STR = {"true": True, "1": True, "ja": True, "yes": True, "on": True,
             "false": False, "0": False, "nein": False, "no": False, "off": False}


# Ziele, die als Argument an ping/traceroute gehen: nur IP-Adressen und Hostnamen.
HOST_KEYS = frozenset({"ping_target_local", "ping_target_internet", "local_floor_switch",
                       "local_internet_extra"})


def _check_host(value: str) -> str:
    from ncommon.hosts import is_valid_target
    if not is_valid_target(value):
        raise ValueError("Nur IP-Adresse oder Hostname erlaubt (Buchstaben, Ziffern, '.', '-', ':'; "
                         "nicht mit '-' beginnend)")
    return value


def _check_watch_targets(value: list) -> list:
    for t in value:
        if not isinstance(t, dict):
            raise ValueError("Jeder Wächter braucht name/host/port")
        host = str(t.get("host") or "").strip()
        if host:
            try:
                _check_host(host)
            except ValueError as e:
                raise ValueError(f"Wächter '{t.get('name') or host}': {e}") from None
    return value


def coerce(key: str, value: Any) -> Any:
    """Prüft und wandelt einen Wert passend zum Schema. Wirft ValueError mit deutscher Meldung.
    None und "" werden unverändert durchgereicht (bedeuten "nicht ändern", siehe store.update)."""
    spec = BY_KEY[key]
    if value is None or value == "":
        return value
    t = spec.type
    if t == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in _BOOL_STR:
            return _BOOL_STR[value.strip().lower()]
        raise ValueError("Ja/Nein-Wert erwartet")
    if t in ("int", "float"):
        if isinstance(value, bool):
            raise ValueError("Zahl erwartet")
        try:
            num = float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            raise ValueError("Zahl erwartet") from None
        if t == "int":
            if num != int(num):
                raise ValueError("Ganze Zahl erwartet")
            num = int(num)
        if spec.min is not None and num < spec.min:
            raise ValueError(f"Mindestens {spec.min:g}")
        if spec.max is not None and num > spec.max:
            raise ValueError(f"Höchstens {spec.max:g}")
        return num
    if t == "str":
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError("Text erwartet")
        value = str(value).strip()
        if spec.choices is not None and value not in spec.choices:
            raise ValueError(f"Erlaubt: {', '.join(spec.choices)}")
        if key in HOST_KEYS and value:
            _check_host(value)
        return value
    if t == "list":
        if not isinstance(value, list):
            raise ValueError("Liste erwartet")
        if key == "watch_targets":
            return _check_watch_targets(value)
        return value
    if t == "dict":
        if not isinstance(value, dict):
            raise ValueError("Objekt erwartet")
        return value
    raise ValueError(f"Unbekannter Typ {t}")


def describe() -> dict:
    """Schema für die Oberfläche."""
    return {"groups": GROUPS, "settings": [s.describe() for s in SETTINGS]}
