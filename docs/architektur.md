# NightmareCatcher 2.0 – Architektur für Paket-Entwickler

Kurzreferenz für die Pakete P1–P9. Den API-Vertrag beschreibt
[`docs/api-v2.md`](api-v2.md), das Gesamtkonzept liegt unter
`konzept/nightmarecatcher-2-konzept.md`. Bei Widersprüchen gilt der Code.

---

## 1. Ordnerstruktur

```
common/ncommon/               gemeinsam für Server und Agent (Agent stellt in P1 um)
  categories.py               Ereignis-Kategorien, Severities, Bereiche, Quellen – einzige Quelle
  floors.py                   FLOOR_LABELS (Keller, EG, 1.OG, 2.OG), guess_floor(name)
  ping.py                     Ping, TCP-Dienst-Check, Traceroute über System-Kommandos (ohne Admin-Rechte)
  settings_store.py           Logik „Empfehlung folgen“ (bootstrap, apply_update) über ein KV-Backend
  autostart.py                Windows-Autostart (HKCU\…\Run), anderswo wirkungslos
  tray.py                     Tray-Symbol (P9 ersetzt das Motiv)
  version.py                  APP_VERSION, GITHUB_REPO, version_tuple()

server/
  run.py                      Start (Tray, Browser, uvicorn)
  static/                     Oberfläche: index.html (2.0, css/, js/), legacy.html (alte v1.4-Übersicht),
                              settings.html (nur noch Weiterleitung auf /#/settings)
  nc/
    __init__.py               hängt common/ in sys.path ein
    app.py                    App-Fabrik: Modul-Discovery, Router, Loops, 501-Platzhalter – kein Paket ändert sie
    core/                     Basis: Registrierung, Ereignisse, Bewertung, Zustand, Zugangsschutz
      registry.py             register_router, register_loop, register_startup, register_shutdown, supervise
      events.py               emit(), Cooldown, add_listener
      grading.py              grade(value, warn, crit), worst(levels), LEVEL_ORDER
      state.py                Laufzeitzustand im Speicher (RingBuffer, gateway_health, ping_samples, …)
      auth.py                 require_admin, require_agent
      timerange.py            RANGES 5m|1h|24h|7d|30d, seconds(), since()
      config.py               config.yaml: nur Host/Port, DB-Pfad, einmalige Startbefüllung
      maintenance.py          Basis-Loops prune (stündlich) und update_check (täglich)
    db/                       SQLite: conn.py, schema.py (Migrationen), retention.py, ein repo_*.py je Tabelle
    settings/                 schema.py (alle Schlüssel), store.py (lesen/schreiben)
    api/                      HTTP-Endpunkte; je Paket eine eigene Datei
      models.py               Pydantic-Modelle des Vertrags
      _contract.py            Liste der 501-Platzhalter
      ingest.py, dashboard.py, admin.py   Basis (B1)
      diagnosis.py (P3), lan.py (P2), bridge.py (P4), notify.py (P5), clients.py, topology.py (P7)
    collectors/               Hintergrund-Abfragen (Basis + P2)
      ping.py                 Loop server_ping: Dauerping Gateway/Internet und Geräte-Wächter (Ping/TCP)
      unifi_poll.py           Loop unifi_poll: ein Abruf über den Hybrid-Adapter, dann alle Detektoren
      unifi_devices.py        Inventar, Umbenennung, Etagen-Automatik, offline
      unifi_ports.py          Port-Fehler/-Drops, Link getrennt, Link-Geschwindigkeit gefallen
      unifi_wifi.py           Funk-Zufriedenheit, Kanalauslastung, Roaming
      ap_names.py             AP-Name zu Geräte-MAC oder BSSID (für Roaming-Texte)
      unifi_gateway.py        Gateway-Last (schreibt state.gateway_health), WAN-Grundabfrage → wan_context
      unifi_clients.py        Clients je AP/Port, WLAN-Werte je Client, Netzplan (topology_links), neue Geräte
      controller_log.py       Controller-Log und Alarme (nur alte API)
      lan_throughput.py       interner Durchsatz für die Tachos → lan_throughput (Bit/s)
      _util.py                kleine Helfer
    unifi/                    UniFi-Anbindung (P2)
      client.py               alte API (Login mit Nutzer/Passwort, stat/device, stat/sta, …)
      integration.py          IntegrationClient: Integration API mit API-Key (X-API-KEY)
      adapter.py              Hybrid-Adapter: holt in einem Abruf alles für die Collectors
      normalize.py            übersetzt Integration-API-Antworten ins Format der alten API
      session.py              gemeinsame Clients, neu angelegt bei geänderten Zugangsdaten
    diagnosis/                Diagnose (P3)
      engine.py               Loop diagnosis: Befunde → Diagnose-Satz, Störungsfälle, Marker, IncidentSummary.level
      rules.py                Regelwerk (Befunde mit Konfidenz, Ort, Belegen)
      snapshot.py             Momentaufnahme aller Daten für die Regeln (nur lesend)
      health.py               Ampel je Bereich, Etagen-Kacheln
      latency.py              Latenz-Verteilung p50/p95/p99
      patterns.py             Heatmap und Wiederkehr-Muster
    bridge/                   Brücke zum Speed-Monitor (P4)
      prometheus.py           Loop bridge_prometheus: Werte vom Prometheus-Endpunkt → wan_context
      webhook.py              eingehender Webhook → Ereignis bridge_alert, ggf. wan_context (source webhook)
      context.py              bester verfügbarer Internet-Kontext mit Rückfall
      home_health.py          Ampel „Heimnetz“ für GET /api/v2/home-health
    notify/                   Benachrichtigungen (P5)
      dispatcher.py           Loop notify_dispatch: Filter, Bündelung, Störungsfälle, Ruhezeit, Versand
      channels.py             Kanäle ntfy, Telegram, Gotify, Webhook, Mail (Sofort), MQTT
      policy.py               Mindest-Schwere, Ruhezeit, Kategorie-Schalter
      mqtt.py                 Loop notify_mqtt: Zustand + Home-Assistant-Discovery (eigener Mini-Client)
      mail_report.py          Loop mail_report: periodischer Mail-Bericht
      mailer.py               SMTP-Versand und Berichtstext

tests/
  conftest.py                 gemeinsame Fixtures (Basis)
  core/                       Tests der Basis
  <paket>/                    je Paket ein eigener Ordner (agent/, collectors/, diagnosis/, bridge/, notify/, …)
```

---

## 2. Endpunkte und Loops registrieren

`app.py` importiert beim Start **alle Module** (rekursiv) in `nc.api`,
`nc.collectors`, `nc.unifi`, `nc.diagnosis`, `nc.bridge`, `nc.notify`. Module, deren
Name mit `test` beginnt, werden übersprungen. Ein Fehler beim Import eines Moduls
wird geloggt und stoppt den Server nicht (das Modul fehlt dann einfach).

Jedes Modul registriert sich selbst über `nc/core/registry.py`:

| Funktion | Zweck |
|---|---|
| `register_router(router, name=None)` | APIRouter einbinden; Schlüssel = Modulname (+ `name`), erneutes Importieren ersetzt statt verdoppelt |
| `@register_loop("name")` | async-Funktion als Hintergrund-Loop (läuft endlos); Name muss eindeutig sein |
| `@register_startup` | async-Hook beim Start (nach DB-Init und Settings, vor den Loops) |
| `@register_shutdown` | async-Hook beim Beenden (nach dem Abbruch der Loops; Fehler werden geloggt) |

**Loop-Aufsicht (`supervise`)**: Stürzt ein Loop ab oder endet er unerwartet, wird das
mit Traceback geloggt, `restarts` erhöht, `last_error` gesetzt und der Loop nach einer
wachsenden Pause neu gestartet (5 s, verdoppelt bis 5 min; lief er länger als 5 min
stabil, beginnt die Pause wieder bei 5 s). Der Zustand ist über
`GET /api/v2/admin/loops` sichtbar. Mit `NC_NO_LOOPS=1` oder
`create_app(start_loops=False)` laufen keine Loops (Tests).

Beispiel (P4, `server/nc/bridge/prometheus.py` und `server/nc/api/bridge.py`):

```python
# server/nc/bridge/prometheus.py
import asyncio

from nc.core.events import emit
from nc.core.registry import register_loop, register_shutdown
from nc.db import repo_wan_context
from nc.settings import store as settings


@register_loop("bridge_prometheus")
async def poll_prometheus() -> None:
    while True:
        s = settings.get_all(mask_secrets=False)
        if s["bridge_enabled"] and s["bridge_prom_url"]:
            values = await fetch(s["bridge_prom_url"])          # eigener async-Code
            await asyncio.to_thread(repo_wan_context.insert, "speed_monitor",
                                    latency_ms=values.get("latency_ms"))
        await asyncio.sleep(s["bridge_poll_seconds"])


@register_shutdown
async def close_http() -> None:
    ...
```

```python
# server/nc/api/bridge.py
import time

from fastapi import APIRouter
from ncommon.version import APP_VERSION

from nc.api.models import HomeHealthOut
from nc.core.registry import register_router

router = APIRouter(tags=["bridge"])
register_router(router)


@router.get("/api/v2/home-health", response_model=HomeHealthOut)
def home_health() -> HomeHealthOut:          # normale def: läuft im Threadpool
    return HomeHealthOut(level="ok", text="Heimnetz in Ordnung", ts=time.time(), version=APP_VERSION)
```

**501-Platzhalter**: Nach dem Einbinden aller Router hängt `app.py` für jeden Eintrag
aus `nc/api/_contract.py` einen Platzhalter an, der 501 mit `NotImplementedOut`
liefert – aber nur, wenn noch keine Route mit derselben Methode und demselben Pfad
existiert (Pfad-Parameternamen spielen keine Rolle). Ein Paket legt seinen Endpunkt
also einfach in der eigenen Datei an; `_contract.py` bleibt unverändert. Weil die
Paket-Router zuerst eingebunden werden, beantwortet zur Laufzeit immer die Paket-Route
die Anfrage (siehe Hinweis zu neueren FastAPI-Versionen in Abschnitt 10).

---

## 3. Ereignisse (`nc/core/events.py`)

Ereignisse werden **nur** über `emit()` geschrieben, nie direkt über `repo_events.insert`.

```python
from nc.core.events import emit

event_id = emit("unifi", "warning", "port_errors", "Port 3 an 'Switch EG': +12 Fehler",
                device_name="Switch EG", floor="EG", detail={"port_idx": 3},
                cooldown_key=("aa:bb:cc:00:00:02", "port3"), cooldown=300)
```

- Signatur: `emit(source, severity, category, message, *, device_name=None, floor=None,
  detail=None, ts=None, cooldown_key=None, cooldown=None) -> Optional[int]`.
- `severity` muss in `SEVERITIES`, `category` in `CATEGORIES` stehen, sonst
  `InvalidEvent`. Quellen (`source`) laut `SOURCES`: `agent`, `server`, `unifi`,
  `user`, `diagnosis`, `bridge`, `system`.
- **Cooldown**: Mit `cooldown_key` wird ein andauernder Zustand höchstens einmal je
  `cooldown` Sekunden gemeldet (Schlüssel intern `(category, cooldown_key)`; Standard
  = Einstellung `event_cooldown_seconds`, 300 s). Greift der Cooldown, gibt `emit`
  `None` zurück und speichert nichts. `should_fire(key, cooldown)` ist auch einzeln nutzbar.
- **Listener** (für P3 Diagnose, P5 Benachrichtigungen): `add_listener(fn)` (auch als
  Decorator). `fn(event: dict)` bekommt jedes gespeicherte Ereignis mit `id, ts,
  source, severity, category, device_name, floor, message, detail`. Listener laufen
  **synchron im Thread des Aufrufers** von `emit`; sie müssen schnell sein und dürfen
  nicht blockieren (Arbeit in eine Queue legen). Fehler im Listener werden geloggt und
  brechen `emit` nicht ab. Doppelte Registrierung (gleiches Modul + Name) ersetzt den
  alten Listener. `remove_listener(fn)` entfernt ihn.
- `emit` ist synchron (DB). In async-Code: `await asyncio.to_thread(emit, ...)`.
- `events.reset()` leert nur die Cooldowns (das `nc_db`-Fixture ruft es vor jedem Test
  auf). Beim Import registrierte Listener bleiben erhalten; `events.clear_listeners()`
  leert sie bei Bedarf. Listener, die ein Test selbst anmeldet, am Ende mit
  `remove_listener` wieder abmelden.
- **Kategorien** stehen nur in `common/ncommon/categories.py` (`label`, `area`,
  `toggle`). Neue Kategorien sind ein „Änderungswunsch Basis“. Agenten dürfen nur
  `AGENT_CATEGORIES` melden (`packet_loss`, `jitter`, `disconnect`, `wifi_signal`,
  `traceroute`). Ist der `toggle`-Schalter einer Kategorie aus, wird sie u. a. in
  `/api/health-summary` ignoriert.

---

## 4. Datenbank (`nc/db/`)

- **`conn.py`**: eine gemeinsame SQLite-Verbindung (WAL, `synchronous=NORMAL`,
  `foreign_keys=ON`) mit `RLock`. `init(path)` öffnet und migriert, `close()`,
  `connection()`, `tx()` (Schreib-Transaktion unter dem Lock, Commit/Rollback),
  `query(sql, params)`, `query_one(sql, params)`.
- **`schema.py`**: versionierte Migrationen über `PRAGMA user_version`. Liste
  `MIGRATIONS`: `_m1_v14_schema` (v1.4-Schema idempotent, inkl. Übernahme der alten
  `unifi_snapshots`), `_m2_v20_model` (2.0-Tabellen, neue Spalten in `measurements`).
  **Neue Migrationen nur anhängen, nie bestehende ändern** (Änderungswunsch Basis).
- **Repos sind synchron.** In Loops über `await asyncio.to_thread(repo_x.f, ...)`
  aufrufen; Endpunkte, die nur DB-Arbeit machen, als normale `def` deklarieren
  (FastAPI führt sie im Threadpool aus). JSON-Spalten über `nc/db/_util.py`
  (`dumps`, `loads`).

### Repos

| Repo | Tabelle(n) | Hauptfunktionen |
|---|---|---|
| `repo_measurements` | `measurements` | `insert(...)`, `latest_per_device_target()`, `device_status(...)`, `series(device_name, target_label, since_ts, until_ts)`, `devices()` |
| `repo_events` | `events` | `insert` (nur über `emit`), `get`, `get_many(ids)`, `recent(limit)`, `with_correlation(limit, window_seconds)`, `since(ts, until_ts)`, `after_id(last_id)`, `max_id()`, `search(since_ts, …, severity, category, device_name, floor, limit)` |
| `repo_incidents` | `incidents`, `incident_events` | `open_incident(title, cause_rule, confidence, scope, opened_ts)`, `update(...)`, `close(id, closed_ts)`, `attach_events(id, event_ids)`, `get`, `event_ids`, `incident_for_event`, `list_open()`, `list_range(since_ts, until_ts, status, limit)`, `event_counts(ids)` |
| `repo_clients` | `clients`, `client_samples` | `upsert(mac, seen_ts, **fields)` (→ True wenn neu), `set_known`, `get`, `find_by_name`, `list_all(active_since)`, `insert_sample(mac, source, ts, rssi, channel, band, bssid, tx_rate_mbps)`, `samples(mac, since_ts, until_ts)` |
| `repo_traceroutes` | `traceroutes` | `insert(device_name, target, trigger, hops, ts)`, `get`, `between(since_ts, until_ts, device_name)` |
| `repo_agent_commands` | `agent_commands` | `create(device_name, kind, payload)`, `pick_pending(device_name)` (Verfall nach `EXPIRE_SECONDS` = 600 s), `complete(id, device_name, result)`, `get`, `recent(device_name, limit)` |
| `repo_wan_context` | `wan_context` | `insert(source, ts, up, latency_ms, down_bps, up_bps, loss_percent, jitter_ms)`, `latest(source)`, `between(since_ts, until_ts, source)`; `source`: `unifi_gateway` \| `speed_monitor` \| `webhook` |
| `repo_topology` | `topology_links` | `upsert(child_mac, parent_mac, port, ts)`, `all_links()` |
| `repo_lan_throughput` | `lan_throughput`, `lan_throughput_5m` | `insert(samples, ts)` (Bit/s, `port_idx` None = Uplink), `utilization_pct(rx, tx, link_mbps)`, `latest(device_mac, uplinks_only)`, `query_range(device_mac, port_idx, since_ts, until_ts, max_points=120)`, `compact(now)` |
| `repo_notify_log` | `notify_log` | `insert(channel, status, incident_id, detail, ts)`, `recent(limit, channel)`, `last_sent(channel, incident_id)` |
| `repo_unifi` | `unifi_devices`, `device_floor_map` | `upsert_device(ts, mac, name, dtype, state, raw)`, `latest_devices()`, `latest_names()`, `set_floor(mac, floor, source)`, `floor_map()`, `floor_entries()` |
| `repo_ping` | `ping_history` | `insert(ts, samples)`, `raw(target, since_ts, until_ts)`, `history(target, since_ts, max_points)` |
| `repo_settings` | `settings` | `get(key, default)`, `has(key)`, `set(key, value)`, `Backend` (KV für `ncommon.settings_store`) |
| `repo_speedtest` | `speedtest_history` | nur noch `history(since_ts)` (Altdaten) |

Jedes Repo hat zusätzlich `prune(...)` für die Bereinigung.

### Aufbewahrung (`retention.py`, Loop `prune` stündlich)

| Daten | Frist |
|---|---|
| `unifi_devices` | 1 Tag |
| `ping_history`, `lan_throughput` (Rohwerte) | 3 Tage |
| `measurements`, `client_samples` | 14 Tage |
| `agent_commands`, `topology_links` | 7 Tage |
| `traceroutes`, `wan_context`, `lan_throughput_5m` | 30 Tage |
| `events`, `notify_log`, `speedtest_history`, unbekannte `clients` | 90 Tage |
| `incidents` | 180 Tage |

Der Prune-Lauf verdichtet `lan_throughput` vorher auf 5-Minuten-Buckets
(`repo_lan_throughput.compact`).

---

## 5. Einstellungen (`nc/settings/`)

- **`schema.py`**: Liste `SETTINGS` aus `Setting(key, type, default, group, label,
  secret, threshold, advanced, choices, min, max, unit, help)`. Typen: `bool`, `int`,
  `float`, `str`, `list`, `dict`.
  - `secret`: in Antworten nur `true/false`, leere Eingabe behält den Wert. Leeren nur
    ausdrücklich über `PUT …/settings` mit `{"_clear": ["agent_token", …]}`
    (`store.clear_secrets`).
  - `threshold`: Schwellwert; folgt bei Bestands-DBs beim ersten Start weiter der Empfehlung.
  - `choices`: erlaubte Werte (str); `min`/`max`: Grenzen (int/float); `advanced`: unter „Erweitert“.
  - Abgeleitet: `BY_KEY`, `DEFAULTS`, `SECRET_KEYS`, `THRESHOLD_KEYS`; entfernte
    v1-Schlüssel in `REMOVED_KEYS`. `coerce(key, value)` prüft/wandelt, `describe()`
    liefert das Schema für `GET /api/v2/admin/settings/schema`.
  - Neue Schlüssel nur hier ergänzen (Änderungswunsch Basis).
- **`store.py`**: `get(key)` (unmaskiert), `get_all(mask_secrets=True)`,
  `get_recommended()`, `validate(partial)`, `update(partial)` (alles oder nichts, wirft
  `SettingsError` mit `.errors = {key: Meldung}`, gibt geänderte Schlüssel zurück),
  `invalidate_cache()`, `seed_from_bootstrap(cfg)`, `validate_clear(keys, partial)` und
  `clear_secrets(keys)` (Geheimnisse leeren, nur `SECRET_KEYS`). Werte werden gecacht.
  Nicht manuell geänderte Werte folgen bei Updates der Empfehlung; `None`/`""` bedeutet
  „nicht ändern“.

### Gruppen

`general` Allgemein · `unifi` UniFi-Controller · `monitor` Überwachung · `ping`
Dauerping · `watch` Geräte-Wächter · `agents` Agenten · `wifi` WLAN · `lan` LAN und
Switches · `gateway` Gateway · `bridge` Speed-Monitor · `notify` Benachrichtigungen ·
`mail` E-Mail · `mqtt` MQTT / Home Assistant · `security` Sicherheit

### Neue Schlüssel in 2.0

| Gruppe | Schlüssel |
|---|---|
| general | `theme` (`unifi` \| `hell` \| `radler`), `event_cooldown_seconds`, `diagnosis_min_confidence` (0,4), `incident_close_after_seconds` (600) |
| unifi | `unifi_api_key` (secret) |
| monitor | `monitor_lan_throughput` |
| agents | `wifi_rssi_warn_dbm`, `wifi_rssi_crit_dbm`, `traceroute_auto` |
| lan | `lan_util_warn_pct` (70), `lan_util_crit_pct` (90) |
| bridge | `bridge_enabled`, `bridge_prom_url`, `bridge_poll_seconds`, `bridge_webhook_token` (secret) |
| notify | `notify_min_severity`, `notify_bundle_minutes`, `notify_quiet_hours_start`, `notify_quiet_hours_end`, `notify_quiet_critical` (true), `notify_dashboard_url`, `notify_ntfy_enabled/_url/_topic/_token`, `notify_telegram_enabled/_bot_token/_chat_id`, `notify_gotify_enabled/_url/_token`, `notify_webhook_enabled/_url` |
| mqtt | `mqtt_enabled`, `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password` (secret), `mqtt_topic_prefix`, `mqtt_ha_discovery`, `mqtt_interval_seconds` (60) |
| security | `agent_token` (secret) |

Entfallen (`REMOVED_KEYS`): `wan_max_mbps`, `throughput_poll_seconds`,
`speedtest_interval_hours`, `speedtest_warn_percent`.

---

## 6. Laufzeitzustand (`nc/core/state.py`)

Nur im Speicher; alles, was einen Neustart überleben muss, gehört in die DB.

| Name | Inhalt | Schreiber |
|---|---|---|
| `gateway_health: dict` | cpu, mem, temp, uptime, wan_latency_ms, wan_status, www_status, `levels{cpu, mem, temp, wan_latency}` | `collectors/unifi_gateway.py` |
| `ping_samples: dict[str, RingBuffer]` | je Ziel-Label `{"ts", "rtt"}` (`rtt` None = Timeout); anlegen über `ping_buffer(label, maxlen=150)` | `collectors/ping.py` |
| `latest_release: dict` | `tag`, `url`, `checked` | `core/maintenance.py` |

`RingBuffer(maxlen)` ist thread-sicher (`append`, `items`, `last`). `state.reset()`
leert alles (Tests).

---

## 7. Tests

- Ausführen im Projektordner: `python -m pytest tests -q`.
- `tests/conftest.py` (Basis) hängt `server/` und `common/` in `sys.path` und stellt bereit:
  - `nc_db` – frische DB in `tmp_path`, Settings neu befüllt, `events.reset()`,
    `state.reset()`, `auth.reset_rate_limit()`, `nc.collectors.reset_all()` (Zustand
    der UniFi-Collectors); setzt `NC_NO_LOOPS=1`.
  - `nc_app` – `create_app(start_loops=False, init_db=False)` auf der DB von `nc_db`.
  - `clients` – Tupel `(remote, local)` von `TestClient`s: Anfragen von
    `192.168.1.50` bzw. vom Server-PC `127.0.0.1` (für Admin-Schutz-Tests).
- Hinweis: Ohne `with TestClient(...)` läuft die Lifespan der App nicht, d. h.
  `register_startup`-Hooks werden dann nicht ausgeführt.
- Jedes Paket legt seine Tests in einen eigenen Ordner `tests/<paket>/`
  (z. B. `tests/collectors/`, `tests/diagnosis/`, `tests/bridge/`, `tests/notify/`,
  `tests/agent/`). Die Basis-Tests liegen in `tests/core/`.

---

## 8. Wer schreibt wo

Gemeinsame Dateien gehören der Basis: `server/nc/app.py`, `server/nc/core/*`,
`server/nc/db/*` (inkl. `schema.py` und Repos), `server/nc/settings/*`,
`server/nc/api/models.py`, `_contract.py`, `ingest.py`, `dashboard.py`,
`admin.py`, `common/ncommon/*`, `tests/conftest.py`, `tests/core/`, sowie aus B2
`static/css/tokens.css` und `static/js/components/*`. Braucht ein Paket dort eine
Änderung, beschreibt es sie im PR unter „Änderungswunsch Basis“ und arbeitet mit
einer lokalen Ergänzung im eigenen Ordner weiter.

| Paket | Inhalt | Schreibt nur in |
|---|---|---|
| P1 Agent 2.0 | WLAN-Telemetrie, Traceroute, Befehlskanal, Umstieg auf `ncommon`, Agent-Token | `agent/`, `tests/agent/` |
| P2 UniFi-Collectors | Hybrid-Adapter, Clients/Topologie, Detektoren, interner Durchsatz | `server/nc/collectors/`, `server/nc/unifi/`, `server/nc/api/lan.py`, `tests/collectors/` (Collector `collectors/lan_throughput.py`) |
| P3 Diagnose | Regelwerk, Störungsfälle, Marker, Latenz-Verteilung, Muster | `server/nc/diagnosis/`, `server/nc/api/diagnosis.py`, `tests/diagnosis/` |
| P4 Speed-Monitor-Brücke | Prometheus-Abruf, Webhook, `home-health` | `server/nc/bridge/`, `server/nc/api/bridge.py`, `tests/bridge/` |
| P5 Benachrichtigungen | Mail, ntfy, Telegram, Gotify, Webhook, MQTT; Mail-Loops umziehen | `server/nc/notify/`, `server/nc/api/notify.py`, `tests/notify/` |
| P6 Oberfläche Übersicht + Störungen | Seiten Übersicht/Störungen (inkl. Reihe „Interner Verkehr“) | `server/static/js/pages/overview/`, `server/static/js/pages/incidents/` |
| P7 Oberfläche Geräte + Netz + Muster | Seiten, dazu Endpunkte Clients/Topologie | `server/static/js/pages/devices/`, `.../pages/network/`, `.../pages/patterns/`, `server/nc/api/clients.py`, `server/nc/api/topology.py` |
| P8 Oberfläche Einstellungen | neue Einstellungen-Seite, Entfernen von `static/settings.html` | `server/static/js/pages/settings/` |
| P9 Build, CI, Icon | Windows-CI, ruff, Entwurfs-Release, Icon | `.github/workflows/`, `server/build_exe.ps1`, `agent/build_exe.ps1`, `assets/` |

Abhängigkeiten zwischen Paketen laufen nur über den API-Vertrag und die Repos.
Frontend-Pakete dürfen Beispieldaten in `static/dev/fixtures/<paket>.json` ablegen.

---

## 9. Was aus v1.4 noch als „legacy“ läuft

| Teil | Heute | Wie es weitergeht |
|---|---|---|
| ~~`server/nc/collectors/unifi_legacy.py`~~ | **entfernt**; die v1.4-UniFi-Abfrage ist auf die P2-Module verteilt (Abschnitt 1), Tests setzen den Zustand über `nc.collectors.reset_all()` zurück | – |
| ~~`server/nc/notify/mail_legacy.py`~~ | **entfernt** (P5). Periodischer Bericht: `notify/mail_report.py` (Loop `mail_report`); Sofort-Alarm per Mail läuft über den Dispatcher (Kanal `mail`, Schalter `mail_instant_alerts`, Cooldown `mail_instant_cooldown_minutes`, Zeitmarke `mail_last_instant_ts`) | – |
| ~~`static/settings.html`~~ (alte Einstellungen) | ersetzt durch die P8-Seite `/#/settings`; die Datei leitet nur noch dorthin weiter | Weiterleitung kann bleiben |
| Alte Admin-Pfade `/api/settings`, `/api/settings/defaults`, `/api/settings/export`, `/api/settings/import`, `/api/unifi/floor-map`, `/api/autostart`, `/api/admin/status`, `/api/admin/password`, `/api/settings/mail/test`, `/api/settings/unifi/test` | Aliase der `/api/v2/admin/*`-Endpunkte (gleiche Funktion, nicht im OpenAPI-Schema); die neue Oberfläche nutzt sie nicht mehr | können entfallen (Änderungswunsch Basis), sobald keine Fremd-Skripte sie mehr brauchen |
| `static/legacy.html` (alte v1.4-Übersicht, Menü „Alte Übersicht (v1.4)“) mit `/api/status`, `/api/events`, `/api/heatmap`, `/api/server-pings`, `/api/history`, `/api/health-summary`, `/api/gateway/health`, `/api/mark`, `/api/unifi/devices`, `/api/version` | v1-Lesepfade; einige nutzt auch die neue Oberfläche weiter (`/api/health-summary`, `/api/mark` als Rückfall) | bleiben, solange `legacy.html` angeboten wird; 2.0-Gegenstücke: `/api/v2/overview`, `/api/v2/events`, `/api/v2/patterns`, `/api/v2/mark` |
| `/api/speedtest`, `/api/unifi/throughput` | nur Altdaten bzw. leer, `"removed": true` (Speedtest/WAN liegen beim Speed-Monitor, interner Durchsatz unter `/api/v2/lan/throughput`) | entfallen mit `legacy.html` |

---

## 10. Bekannte Stolpersteine

- **Platzhalter-Erkennung:** `_add_contract_stubs` liest die Pfade direkt aus den
  registrierten Routern (neuere FastAPI-Versionen klappen eingebundene Router nicht mehr
  in `app.router.routes` auf). Stellt ein Paket einen Vertrags-Pfad bereit, entfällt der
  501-Platzhalter auch im OpenAPI-Schema.
- **Raten in Bit/s:** UniFi liefert `rx_bytes-r`/`tx_bytes-r` in Byte/s. Vor
  `repo_lan_throughput.insert` mit 8 multiplizieren; `utilization_pct` rechnet ohne
  weiteren Faktor 8.
- **Listener in Tests:** `events.reset()` leert nur Cooldowns; Listener bleiben registriert (siehe Abschnitt 3).
