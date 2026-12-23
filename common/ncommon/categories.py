"""Ereignis-Kategorien: einzige Quelle für Server, Agent und Oberfläche.

Jede Kategorie hat
- label:  deutscher Anzeigename,
- area:   Bereich der Gesundheits-Ampel (agents, lan, wlan, gateway, internet,
          system, user),
- toggle: Überwachungs-Schalter in den Einstellungen, der die Kategorie
          stummschaltet (None = immer aktiv).

Neue Kategorien werden nur hier ergänzt (Änderungswunsch an die Basis).
Die Oberfläche lädt sie über GET /api/v2/meta/categories.
"""
from __future__ import annotations

SEVERITIES = ("info", "warning", "critical")
SEVERITY_LABELS = {"critical": "KRITISCH", "warning": "Warnung", "info": "Hinweis"}

AREAS = {
    "agents": "Agenten",
    "lan": "LAN",
    "wlan": "WLAN",
    "gateway": "Gateway",
    "internet": "Internet-Kontext",
    "system": "System",
    "user": "Nutzer",
}

SOURCES = {
    "agent": "Agent",
    "server": "Server",
    "unifi": "UniFi",
    "user": "Nutzer",
    "diagnosis": "Diagnose",
    "bridge": "Speed-Monitor",
    "system": "System",
}

CATEGORIES: dict[str, dict] = {
    # Agenten-Messungen
    "packet_loss":      {"label": "Paketverlust",          "area": "agents",   "toggle": "monitor_agents"},
    "jitter":           {"label": "Jitter",                "area": "agents",   "toggle": "monitor_agents"},
    "disconnect":       {"label": "Verbindungsabbruch",    "area": "agents",   "toggle": "monitor_agents"},
    "wifi_signal":      {"label": "WLAN-Signal schwach",   "area": "wlan",     "toggle": "monitor_agents"},
    "traceroute":       {"label": "Traceroute",            "area": "agents",   "toggle": None},
    # LAN / Switches
    "port_errors":      {"label": "Port-Fehler",           "area": "lan",      "toggle": "monitor_ports"},
    "port_down":        {"label": "Port getrennt",         "area": "lan",      "toggle": "monitor_ports"},
    "port_speed":       {"label": "Link-Geschwindigkeit gefallen", "area": "lan", "toggle": "monitor_ports"},
    "device_offline":   {"label": "Gerät offline",         "area": "lan",      "toggle": "monitor_ports"},
    "lan_saturation":   {"label": "LAN-Auslastung",        "area": "lan",      "toggle": "monitor_lan_throughput"},
    "new_device":       {"label": "Neues Gerät",           "area": "lan",      "toggle": "monitor_new_devices"},
    # WLAN
    "wifi_quality":     {"label": "WLAN-Qualität",         "area": "wlan",     "toggle": "monitor_wifi"},
    "wifi_congestion":  {"label": "WLAN-Auslastung",       "area": "wlan",     "toggle": "monitor_wifi"},
    "wifi_roaming":     {"label": "WLAN-Roaming",          "area": "wlan",     "toggle": "monitor_wifi"},
    # Gateway
    "gateway_load":     {"label": "Router-Auslastung",     "area": "gateway",  "toggle": "monitor_gateway"},
    "gateway_reboot":   {"label": "Router-Neustart",       "area": "gateway",  "toggle": "monitor_gateway"},
    # Internet-Kontext (Grundabfrage am Gateway, Speed-Monitor-Brücke)
    "wan_latency":      {"label": "Internet-Latenz",       "area": "internet", "toggle": "monitor_wan"},
    "wan_status":       {"label": "WAN-Status",            "area": "internet", "toggle": "monitor_wan"},
    "bridge_alert":     {"label": "Speed-Monitor-Meldung", "area": "internet", "toggle": "monitor_wan"},
    "speedtest":        {"label": "Speedtest (alt)",       "area": "internet", "toggle": None},
    # Dauerping des Servers: festes Internet-Ziel (Leitung nach draußen) ...
    "internet_ping_timeout": {"label": "Internet-Ping: Ausfall", "area": "internet", "toggle": "monitor_ping"},
    "internet_ping_latency": {"label": "Internet-Ping: Latenz",  "area": "internet", "toggle": "monitor_ping"},
    # ... und Gateway (drinnen) sowie Geräte-Wächter. Ereignisse vor 2.0 mit
    # ping_timeout/ping_latency und Text „zu Internet“ betrafen noch das Internet-Ziel.
    "ping_timeout":     {"label": "Ping-Ausfall",          "area": "lan",      "toggle": "monitor_ping"},
    "ping_latency":     {"label": "Ping-Latenz",           "area": "lan",      "toggle": "monitor_ping"},
    "watch_timeout":    {"label": "Wächter: Ausfall",      "area": "lan",      "toggle": "monitor_watch"},
    "watch_latency":    {"label": "Wächter: Latenz",       "area": "lan",      "toggle": "monitor_watch"},
    # Controller
    "controller_log":   {"label": "UniFi-Log",             "area": "lan",      "toggle": "monitor_controller_logs"},
    "controller_alarm": {"label": "UniFi-Alarm",           "area": "lan",      "toggle": "monitor_controller_logs"},
    "device_renamed":   {"label": "Namensänderung",        "area": "system",   "toggle": None},
    # Diagnose, Nutzer, System
    "diagnosis":        {"label": "Diagnose",              "area": "system",   "toggle": None},
    "user_marker":      {"label": "Marker",                "area": "user",     "toggle": None},
    "notify_failed":    {"label": "Benachrichtigung fehlgeschlagen", "area": "system", "toggle": None},
    "system":           {"label": "System",                "area": "system",   "toggle": None},
}

CATEGORY_LABELS = {key: c["label"] for key, c in CATEGORIES.items()}
CATEGORY_TOGGLE = {key: c["toggle"] for key, c in CATEGORIES.items() if c["toggle"]}

# Kategorien, die ein Agent melden darf (POST /api/report). Alles andere wird
# mit 422 abgelehnt, damit fremde Clients keine Server-Ereignisse vortäuschen.
AGENT_CATEGORIES = frozenset({"packet_loss", "jitter", "disconnect", "wifi_signal", "traceroute"})


def is_known(category: str) -> bool:
    return category in CATEGORIES


def label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category)
