# NightmareCatcher 2.0: Gesamtkonzept und Arbeitspakete für den Nacht-Run

Stand 23.12.2026, Basis: main c6131b2 (v1.4.0). Ergänzende Dateien: [design-vorgaben.md](design-vorgaben.md), [../abgrenzung/nightmarecatcher-funktionen.md](../abgrenzung/nightmarecatcher-funktionen.md).

Mit **[ANNAHME]** markierte Punkte hat Marc noch nicht entschieden.

---

## 1. Profil

**NightmareCatcher findet heraus, warum es im Heimnetz ruckelt: welches Gerät leidet, wo im Netz (Etage, Switch, Port, Access Point) die Ursache liegt und ob es drinnen oder draußen ist.**

- Drinnen (NightmareCatcher): Agenten auf den PCs, Switches, Ports, APs, WLAN, Clients, Controller-Log, Gateway-CPU/RAM/Temperatur, Geräte-Wächter, Korrelation, Diagnose, Alarme.
- Draußen (udm-wan-speed-monitor): Durchsatz, Speedtest, Bufferbloat am WAN, Tarif, Volumen, Großverbraucher, Ausfälle, öffentliche IP, DNS.
- **[ANNAHME] Option A** (Vorschlag beider Projekte): klare Grenze am WAN mit Datenaustausch.
  - NightmareCatcher **entfernt**: Speedtest-Automatik, Speedmeter-Tachos, Speedtest-Verlauf.
  - NightmareCatcher **behält** als einfache eigene WAN-Abfrage nur WAN-Status und WAN-Latenz am Gateway (für Nutzer ohne Speed-Monitor und für die Korrelation). Ist der Speed-Monitor erreichbar, werden dessen Werte bevorzugt.
  - Internet-Referenz-Ping bleibt bewusst doppelt (Diagnose „WLAN oder Leitung?“).
  - NightmareCatcher **übernimmt** vom Speed-Monitor: Warnung bei neuen Geräten (als Ursachenkandidat).
- **Server ist ein optionales Modul** (Marc, 27.12.). Der Nutzer entscheidet, ob er einen Server will. Funktionen, die ihn brauchen, kommen mit dem Server-Modul und sind ohne es nicht aktivierbar. Einordnung siehe Abschnitt 11.

## 2. Leitidee der Oberfläche

Die Startseite beantwortet in einem Satz: **„Gerade alles in Ordnung“** oder **„Wahrscheinlich: AP 1.OG, Kanal 6 zu 78 % ausgelastet. Betroffen: Notebook-Marc, TV-Box. Seit 20:14.“** Darunter die Belege. Alles andere ist eine Ebene tiefer.

Seiten (Navigation oben, keine Seitenleiste, Optik des Speed-Monitors):
1. **Übersicht**: Diagnose-Karte, Gesundheits-Ampel je Bereich (Agenten, LAN, WLAN, Gateway, Internet-Kontext), offene Störungen, Etagen-Kacheln.
2. **Störungen**: Störungsfälle (gruppierte Ereignisse) mit Zeitachse, Ursache, Belegen, Traceroute-Ergebnissen; Ereignisliste mit Filtern.
3. **Geräte**: Client-zentrierte Sicht. Je Endgerät Latenz-Verteilung (p50/p95/p99), Signal, AP-/BSSID-Wechsel, Switch-Port, Ereignisse.
4. **Netz**: Topologie (Gateway → Switches → APs → Clients) mit Live-Farbe; UniFi-Geräte-Tabelle.
5. **Muster**: Heatmap Wochentag × Stunde, Wiederkehr-Muster („jeden Abend 19–22 Uhr, 2,4 GHz, OG“).
6. **Einstellungen**: in Abschnitte gegliedert, Grundeinstellungen sichtbar, Schwellwerte unter „Erweitert“.

Zeitraumwahl wie beim Speed-Monitor: 5m, 1h, 24h, 7d, 30d.

## 3. Funktionsumfang 2.0

| # | Funktion | Neu/bestehend | Paket |
|---|---|---|---|
| F1 | Agent: WLAN-Telemetrie je Messung (RSSI/Signal %, Kanal, Band, BSSID, Übertragungsrate) per `netsh wlan show interfaces` | erweitert | P1 |
| F2 | Agent: Traceroute bei Auffälligkeit und auf Befehl (Marker-Knopf), Ergebnis an Server | erweitert | P1 |
| F3 | Agent: Befehlskanal (Agent holt Aufträge beim Report ab), eigene Statusanzeige im Fenster, Optik nach Design-Vorgaben | neu | P1 |
| F4 | UniFi-Hybrid-Adapter: Integration API (API-Key) für Inventar/Status/CPU/RAM, alte API (Nur-Lese-Konto) für WLAN-Werte, Events, Alarme; sauberer Rückfall | neu | P2 |
| F5 | Client-Liste aus UniFi (welcher Client an welchem AP/Port), Uplink-Daten für Topologie, neue Geräte erkennen | neu | P2 |
| F6 | Bestehende Detektoren (Ports, WLAN-Zufriedenheit, Kanalauslastung, Roaming, Controller-Log, Gateway) in Collector-Module überführen | umgebaut | P2 |
| F7 | Diagnose-Engine: Regelwerk mit Gewichtung, Konfidenz und Belegen; Störungsfälle (Incidents) gruppieren Ereignisse; Marker-Knopf löst Analyse-Schnappschuss aus | neu | P3 |
| F8 | Latenz-Verteilung p50/p95/p99 je Gerät und Ziel, Wiederkehr-Muster | neu | P3 |
| F9 | Brücke zum Speed-Monitor: Prometheus-Abruf `:9877/metrics`, Webhook-Empfänger, eigene WAN-Grundabfrage als Rückfall | neu | P4 |
| F10 | Schnittstelle für den Speed-Monitor: `GET /api/v2/home-health` (Ampel „Heimnetz“ + offene Störungen) | neu | P4 |
| F11 | Benachrichtigungen: Mail (bestehend), ntfy, Telegram, Gotify, generischer Webhook; Ruhezeiten, Bündelung | erweitert | P5 |
| F12 | Optional MQTT mit Home-Assistant-Discovery (gleiches Muster wie Speed-Monitor) | neu | P5 |
| F13 | Neue Oberfläche Übersicht + Störungen | neu | P6 |
| F14 | Neue Oberfläche Geräte + Netz (Topologie) + Muster | neu | P7 |
| F15 | Neue Einstellungen-Seite | neu | P8 |
| F16 | Windows-CI, Release-Workflow (baut EXEs, erstellt nur Entwurfs-Release), neues App-Icon | neu | P9 |
| F17 | Sicherheit: Agent-Token für `/api/report`, Prüfung von severity/category, Login-Ratelimit, Proxy-sicheres „lokal“ | erweitert | Basis B1 |
| — | Entfällt: Speedtest-Automatik, Speedmeter, Speedtest-Verlauf (siehe Option A) | entfernt | B1/P6 |

Später (nicht im Nacht-Run): LAN-Lasttest Agent-zu-Agent, Störungsbericht als PDF, geführter Selbsttest, Selbstheilung (PoE-Port neu starten mit Rückfrage), `unifi_core` als gemeinsamer Kern mit dem Speed-Monitor (eigenes Repo, gehört dem anderen Projekt).

## 4. Zielarchitektur

```
common/                     gemeinsam für Server und Agent (B1)
  ncommon/  ping.py, autostart.py, tray.py, settings_store.py, floors.py, categories.py, version.py
server/
  run.py                    Start (bleibt)
  nc/
    app.py                  App-Fabrik: bindet alle Router aus nc/api/* und alle Loops aus nc/collectors/*, nc/notify/*, nc/bridge/*, nc/diagnosis/* automatisch ein (Registrierung per Modul-Discovery, keine zentrale Liste)
    core/  events.py (emit + Cooldown), grading.py, state.py (Ringpuffer), registry.py (Loop-/Router-Registrierung), auth.py
    db/    schema.py (versionierte Migrationen), repo_*.py je Tabelle
    settings/ schema.py (alle Schlüssel inkl. neuer, mit Typ, Default, Gruppe), store.py
    api/   ingest.py, dashboard.py, admin.py (B1) + je Paket eigene Datei
    collectors/  (P2)   diagnosis/ (P3)   bridge/ (P4)   notify/ (P5)
  static/
    css/ tokens.css, base.css, components.css, layout.css  (B2)
    js/core/ api.js (ein Poller, Pause bei verstecktem Tab), format.js, router.js, theme.js (B2)
    js/components/ card, chip, metric, chart (Fläche/Linie), sparkline, heatmap, table, event-list (B2)
    js/pages/<seite>/  je Seite ein Ordner (P6, P7, P8)
    index.html  schlanke Hülle mit Navigation, lädt Seitenmodule (B2)
agent/                      (P1)
tests/  core/ (B1), <paket>/ je Paket eigener Ordner
```

Regeln für Konfliktfreiheit:
- **Jedes Paket schreibt nur in seine Ordner** (Tabelle in Abschnitt 6). Gemeinsame Dateien (`core/*`, `db/schema.py`, `settings/schema.py`, `css/tokens.css`, `components/*`) gehören der Basis. Braucht ein Paket dort eine Änderung, notiert es sie im PR-Text unter „Änderungswunsch Basis“ und arbeitet mit einer lokalen Ergänzung im eigenen Ordner weiter.
- Router und Hintergrund-Loops registrieren sich selbst (Decorator `@register_loop`, `@register_router` in `core/registry.py`); `app.py` importiert alle Module der Paketordner. Kein Paket ändert `app.py`.
- Neue Ereignis-Kategorien stehen zentral in `ncommon/categories.py` (Basis legt alle in diesem Konzept genannten an).

## 5. Gemeinsame Basis (muss vor den Paketen fertig sein)

Zwei Basis-Pakete laufen **gleichzeitig** (keine gemeinsamen Dateien) und werden zuerst in den Integrations-Branch übernommen.

### B1: Backend-Grundgerüst, Datenmodell, API-Vertrag
- Umzug von `server/*.py` in `server/nc/` nach Abschnitt 4, Verhalten von v1.4.0 bleibt erhalten (alle bestehenden Tests grün, angepasst an neue Pfade).
- `common/ncommon/` mit den heute doppelten Teilen (ping, autostart, tray, settings_store, floors). Der Agent importiert sie noch nicht (macht P1).
- `core/events.py` mit `emit()` statt direkter `db.insert_event`-Aufrufe; `categories.py` als einzige Quelle (heute dreifach gepflegt).
- **Datenmodell** mit Schema-Versionierung. Neue Tabellen (leer angelegt, Repos mit Grundfunktionen):
  - `incidents(id, opened_ts, closed_ts, status, title, cause_rule, confidence, scope_json)` und `incident_events(incident_id, event_id)`
  - `clients(mac PK, name, ip, is_wired, ap_mac, switch_mac, switch_port, first_seen, last_seen, is_known)`
  - `client_samples(ts, mac, rssi, channel, band, bssid, tx_rate_mbps, source)` (Quelle Agent oder UniFi)
  - `traceroutes(id, ts, device_name, target, trigger, hops_json)`
  - `agent_commands(id, device_name, created_ts, kind, payload_json, picked_ts, done_ts, result_json)`
  - `wan_context(ts, source, up, latency_ms, down_bps, up_bps, loss_percent, jitter_ms)`
  - `topology_links(child_mac, parent_mac, port, ts)`
  - `notify_log(id, ts, channel, incident_id, status)`
  - `measurements` erhält Spalten `rssi_dbm, band, bssid, tx_rate_mbps`.
  - `speedtest_history` bleibt lesbar (Migration), wird nicht mehr befüllt.
- **Settings-Schema** mit Typprüfung, Gruppen und allen neuen Schlüsseln: `unifi_api_key`, `bridge_prom_url`, `bridge_webhook_token`, `notify_*` (ntfy, telegram, gotify, webhook, quiet_hours), `mqtt_*`, `theme` (unifi/hell/radler), `agent_token`.
- **API-Vertrag** als `docs/api-v2.md` + Pydantic-Modelle in `nc/api/models.py` für alle Endpunkte aus Abschnitt 7. B1 implementiert davon nur ingest, dashboard-Basis und admin; die übrigen liefern 501 mit festem Antwort-Schema, bis das Paket sie füllt.
- Sicherheit F17, Loop-Überwachung (abgestürzte Loops neu starten und loggen), DB-Aufrufe über `asyncio.to_thread`.
- Speedtest-Loop und Durchsatz-Loop entfernen **[ANNAHME Option A]**; WAN-Status/-Latenz aus dem Gateway-Health bleibt.
- Tests unter `tests/core/`.

### B2: Design-System und Seitengerüst
- `static/css/tokens.css` mit allen Tokens aus design-vorgaben.md für drei Themes über `[data-theme="unifi|hell|radler"]`, Standard UniFi; `prefers-color-scheme: light` → Hell, wenn kein Theme gewählt.
- `base.css`, `components.css`, `layout.css` (Breakpoints, Mobil tauglich, Fokus-Stile, Kontraste nach Vorgabe).
- `js/core/api.js` (zentraler Poller, ein Takt, Pause bei verstecktem Tab, Fehlerbanner), `format.js` (`esc`, Zeiten, Labels aus `/api/v2/meta/categories`), `router.js` (Hash-Routing zwischen Seiten), `theme.js`.
- Komponenten: Karte mit Kopfzeile + Status-Chip, Kennzahl mit 5-px-Balken, Flächen-/Liniendiagramm auf Canvas (Stil nach Vorgaben, Zeitraumknöpfe), Sparkline, Heatmap, Tabelle mit Scroll-Container, Ereignisliste, Leerzustand. Jede Komponente mit `aria`-Texten.
- `index.html` als Hülle mit Navigationsleiste (Übersicht, Störungen, Geräte, Netz, Muster, Einstellungen) und je Seite einem leeren Modul `js/pages/<seite>/index.js` mit Vertrag `mount(el)`, `update(data)`, `unmount()`.
- Eine Galerie-Seite `static/dev/gallery.html` mit allen Komponenten in allen Themes (für die Pakete zum Nachschlagen).
- `static/design/tokens.json` (dieselben Werte) für den Agenten.
- Die alte `settings.html` bleibt bis P8 erreichbar.

## 6. Arbeitspakete nach der Basis (alle gleichzeitig)

| Paket | Inhalt | Schreibt nur in | Liest/nutzt |
|---|---|---|---|
| **P1 Agent 2.0** | F1, F2, F3; Umstieg auf `ncommon`; Tk-Optik aus tokens.json; Agent-Token | `agent/`, `tests/agent/` | API-Vertrag ingest + `/api/v2/agent/commands` |
| **P2 UniFi-Collectors** | F4, F5, F6 | `server/nc/collectors/`, `server/nc/unifi/`, `tests/collectors/` | db-Repos, events, settings |
| **P3 Diagnose** | F7, F8; Endpunkte Übersicht (`/api/v2/overview`), Störungen, Mark, Verteilung, Muster | `server/nc/diagnosis/`, `server/nc/api/diagnosis.py`, `tests/diagnosis/` | Repos, Kategorien |
| **P4 Speed-Monitor-Brücke** | F9, F10 | `server/nc/bridge/`, `server/nc/api/bridge.py`, `tests/bridge/` | Repo `wan_context` |
| **P5 Benachrichtigungen** | F11, F12; bestehende Mail-Loops umziehen | `server/nc/notify/`, `server/nc/api/notify.py`, `tests/notify/` | Incidents, settings |
| **P6 Oberfläche Übersicht + Störungen** | F13 | `server/static/js/pages/overview/`, `.../pages/incidents/` | Komponenten B2, API-Vertrag |
| **P7 Oberfläche Geräte + Netz + Muster** | F14; dazu `server/nc/api/clients.py` und `topology.py` (lesen aus Repos) | `server/static/js/pages/devices/`, `.../pages/network/`, `.../pages/patterns/`, `server/nc/api/clients.py`, `server/nc/api/topology.py` | Komponenten B2 |
| **P8 Oberfläche Einstellungen** | F15; alle neuen Schlüssel, UniFi-API-Key, Brücke, Benachrichtigungen, Theme-Wahl | `server/static/js/pages/settings/`, Entfernen von `static/settings.html` | settings-Schema aus B1 |
| **P9 Build, CI, Icon** | F16: Windows-Job in CI, Lint (ruff), Release-Workflow mit EXEs als **Entwurfs**-Release, Icon (Kachel/Stil wie Speed-Monitor, eigenes Motiv), `.ico` für beide EXEs | `.github/workflows/`, `server/build_exe.ps1`, `agent/build_exe.ps1`, `assets/` | — |

Abhängigkeiten zwischen Paketen laufen nur über den API-Vertrag und die Repos aus B1. Ein Frontend-Paket kann gegen 501-Antworten mit Beispieldaten (`static/dev/fixtures/*.json`, je Paket eigene Datei) entwickeln.

### Abschluss (nach den Paketen, ein Paket)
**P10 Integration und Doku**: Pakete im Integrations-Branch zusammenführen, Gesamttests, README neu (Profil, Zusammenspiel mit Speed-Monitor, Einrichtung UniFi-API-Key), CHANGELOG, Migrationshinweis 1.4 → 2.0, Version v2.0.0 setzen. Ergebnis: **ein Entwurfs-PR Integrations-Branch → main** für Marc.

## 7. API v2 (Vertrag, Details legt B1 in docs/api-v2.md fest)

- Ingest: `POST /api/report` (abwärtskompatibel, neue optionale Felder rssi_dbm, band, bssid, tx_rate_mbps), `POST /api/v2/traceroute`, `GET /api/v2/agent/commands?device=` (Agent holt Aufträge)
- Übersicht: `GET /api/v2/overview` (Diagnose-Satz, Bereichs-Ampeln, offene Störungen, Etagen)
- Störungen: `GET /api/v2/incidents`, `GET /api/v2/incidents/{id}`, `POST /api/v2/mark`
- Geräte: `GET /api/v2/clients`, `GET /api/v2/clients/{mac}?range=`
- Netz: `GET /api/v2/topology`, `GET /api/v2/unifi/devices`
- Muster: `GET /api/v2/patterns?range=`, `GET /api/v2/latency/distribution?device=&target=&range=`
- Brücke: `POST /api/v2/bridge/webhook` (Token), `GET /api/v2/home-health` (für den Speed-Monitor)
- Meta: `GET /api/v2/meta/categories`, `GET /api/version`
- Admin: Settings, Export/Import, Tests, Zugangsschutz wie bisher unter `/api/v2/admin/*`; alte Pfade bleiben als Alias, bis P8 fertig ist.

## 8. Ablauf für den Nacht-Run

1. Integrations-Branch `claude/nc2-integration` von main anlegen.
2. **Welle 1 (parallel):** B1 und B2. Jeweils eigener Branch von `claude/nc2-integration`, Entwurfs-PR gegen den Integrations-Branch.
3. B1 und B2 in den Integrations-Branch übernehmen (**[ANNAHME]** Merges nur in diesen Branch, main bleibt unberührt; braucht ggf. Marcs Okay).
4. **Welle 2 (parallel):** P1 bis P9, je eigener Branch von `claude/nc2-integration`, Entwurfs-PR gegen ihn. Jedes Paket: eigene Tests grün, keine Datei außerhalb seiner Ordner geändert.
5. **Welle 3:** P10, ein Entwurfs-PR `claude/nc2-integration` → main.
6. Ungetestet bleiben ohne Marc: echter UniFi-Controller (Integration API + alte API), Windows-netsh-Werte (Windows 11 24H2 verlangt evtl. Ortungsfreigabe), EXE-Build auf echtem Windows. P9 deckt den Build in der CI ab.

## 9. Offene Punkte für Marc

- Option A bestätigen (Speedtest und Speedmeter fliegen raus).
- Ein PC oder mehrere (Konzept geht von mehreren aus).
- Merges in den Integrations-Branch über Nacht erlaubt?
- UniFi-Version und ob ein API-Key angelegt werden darf.
- Speed-Monitor-Schalter „Metriken im LAN“ einschalten, damit die Brücke Daten bekommt.

## 10. Ergänzung: Tachos für den internen Verkehr (Marc, 23.12. 18:22)

Tachos für Durchsatz im Heimnetz (Switches, Ports, APs) gehören zu NightmareCatcher. WAN-Tachos bleiben beim Speed-Monitor.

**Datenquelle (was UniFi liefert):**
- Alte API `stat/device` (Hauptquelle): je Switch `port_table[]` mit `port_idx`, `name`, `up`, `speed` (Link in Mbit/s), `is_uplink`, `rx_bytes-r`, `tx_bytes-r` (Bytes/s, vom Controller gemittelt); je Gerät (Switch, AP) `uplink` mit `rx_bytes-r`, `tx_bytes-r`, `speed`. Der Controller liefert Raten nur im Takt seiner Statistik (ca. 10–30 s), also keine Echtzeit wie ein Speedmeter.
- Integration API `GET /sites/{id}/devices/{id}/statistics/latest` (Rückfall): Uplink-Raten des Geräts (`uplink.txRateBps`/`rxRateBps`), **keine** Raten je Port. **[ANNAHME, am echten Controller prüfen]** Feldnamen laut OpenAPI 10.1.68, Schemata waren bei der Recherche abgeschnitten.
- Je AP gibt es keine Rate je Funkband, nur Uplink-Rate plus Kanalauslastung (schon vorhanden). Der AP-Tacho zeigt deshalb die Uplink-Rate, die Kanalauslastung steht daneben als Kennzahl.
- Auslastung = max(rx, tx) · 8 / (Link-Mbit/s · 10⁶). Ohne Link-Geschwindigkeit (`speed` 0 oder fehlt) zeigt der Tacho nur die Rate, ohne Prozent.

**Datenmodell (B1):**
- `lan_throughput(ts, device_mac, port_idx, rx_bps, tx_bps, link_mbps)`; `port_idx` NULL = Uplink des Geräts. Index `(device_mac, port_idx, ts)`. Aufbewahrung 3 Tage.
- `lan_throughput_5m(ts, device_mac, port_idx, rx_avg_bps, tx_avg_bps, rx_max_bps, tx_max_bps, link_mbps)`, Aufbewahrung 30 Tage (Verdichtung im Prune-Lauf).
- Gespeichert werden nur Uplinks aller Geräte und Ports mit `up`=true (keine leeren Ports).
- Settings: `lan_util_warn_pct` 70, `lan_util_crit_pct` 90 (wie die Balken im Speed-Monitor), `monitor_lan_throughput` true.
- Kategorie `lan_saturation` (Gruppe LAN) in `ncommon/categories.py`.

**API (B1 legt Vertrag und Modelle an, P2 füllt):**
- `GET /api/v2/lan/throughput?range=5m|1h|24h|7d|30d&scope=uplinks|all` →
  ```json
  {"ts": 0, "source": "legacy|integration|none",
   "items": [{"device_mac": "", "device_name": "", "device_type": "usw|uap|ugw",
              "floor": "", "port_idx": null, "port_name": "Uplink", "is_uplink": true,
              "link_mbps": 1000, "rx_bps": 0, "tx_bps": 0,
              "utilization_pct": 12.5, "level": "ok|warning|critical|unknown",
              "history": [{"ts": 0, "rx_bps": 0, "tx_bps": 0}]}]}
  ```
  `history` mit höchstens 120 Punkten (Server verdichtet je Zeitraum). `scope=uplinks` (Standard) liefert nur Geräte-Uplinks, `all` zusätzlich aktive Ports.
- `GET /api/v2/lan/throughput/{device_mac}?range=` → gleiches Schema, alle aktiven Ports dieses Geräts.

**Komponente (B2):** `js/components/gauge.js` (Tacho)
- Stil wie das Speed-Monitor-Icon: Bogen 270°, runde Enden, Spur in `border`, Füllung als Verlauf `down` → `up`; ab 70 % `warning`, ab 90 % `error` (Grenzen als Parameter).
- In der Mitte große Zahl (fett, bis 26 pt) mit Einheit, darunter zwei kleine Werte „↓ rx“ in `down` und „↑ tx“ in `up` (automatisch kbit/Mbit/Gbit).
- Ohne Link-Geschwindigkeit: Bogen leer (Spur), Mitte zeigt die Rate statt Prozent.
- Vertrag: `mount(el, {label, sublabel, warnPct, critPct, size: "s|m|l"})`, `update({utilizationPct|null, rxBps, txBps, linkMbps|null, level})`. `role="meter"`, `aria-valuenow`, `aria-label` mit Klartext. Animation ≤ 300 ms, abschaltbar bei `prefers-reduced-motion`.
- In der Galerie in allen drei Themes und Größen.

**Aufteilung in Welle 2:**
- **P2**: Collector `collectors/lan_throughput.py` (liest die Daten aus dem ohnehin laufenden `stat/device`-Abruf, kein zusätzlicher Abruf), Rückfall Integration API, schreibt Tabellen, Event `lan_saturation` mit Cooldown, Endpunkte in `server/nc/api/lan.py` (zusätzlich zu den Ordnern in Abschnitt 6).
- **P3**: Regel „Uplink X ausgelastet und gleichzeitig Latenz/Verlust bei Agenten hinter X“ → Ursache mit Beleg.
- **P6**: Übersicht bekommt eine Reihe „Interner Verkehr“ mit bis zu 4 Tachos (die am stärksten ausgelasteten Uplinks).
- **P7**: Seite Netz: Tacho je Switch und AP, Klick öffnet die Ports des Geräts mit Mini-Tachos/Balken und Verlauf; Topologie-Linien färben sich nach Auslastung.
- **P8**: Felder für die zwei Schwellwerte und den Schalter.

## 11. Server als optionales Modul (Marc, 27.12.)

Marc: „Der Server wird ein optionales Feature. Was ihn erfordert, kommt mit dem Server-Modul oder später. Ob ein Server gewünscht ist, entscheidet der Nutzer, sonst sind die Module nicht aktivierbar.“

Hintergrund: NightmareCatcher soll später als zuschaltbares Modul in den Speed-Monitor kommen (Konzept des Speed-Monitor-Projekts, Entscheidung nach einer Vorabversion). Dieser Abschnitt ändert nur das Konzept. Code und PR 16 bleiben unverändert.

**Zwei Betriebsarten**
- **Lokal (Grundausstattung, ohne Server):** Läuft auf einem PC, solange die App läuft. Misst von diesem PC aus und fragt den UniFi-Controller direkt ab. Messwerte, Diagnose und Oberfläche bleiben auf diesem PC. Lücken, wenn der PC aus ist.
- **Server-Modul (optional, vom Nutzer eingeschaltet):** Ein dauerhaft laufender, im Heimnetz erreichbarer Server. Er sammelt mehrere Agenten, misst rund um die Uhr und ist von anderen Geräten aus erreichbar. Ist es aus, sind die abhängigen Funktionen in der Oberfläche ausgegraut, mit dem Hinweis „braucht das Server-Modul“.

**Einordnung der Funktionen**

| # | Funktion | Ohne Server | Braucht Server-Modul | Später |
|---|---|---|---|---|
| F1 | WLAN-Telemetrie des eigenen PCs | ja | Werte mehrerer PCs zusammenführen | |
| F2 | Traceroute bei Auffälligkeit | ja, lokal ausgelöst | auf Befehl an andere Agenten | |
| F3 | Agent-Befehlskanal, Agent als eigener Prozess | | ja | |
| F4 | UniFi-Hybrid-Adapter | ja | | |
| F5 | Client-Liste, Uplinks, neue Geräte | ja | | |
| F6 | Detektoren Ports, WLAN, Roaming, Controller-Log, Gateway | ja, während die App läuft | rund um die Uhr | |
| F7 | Diagnose und Störungsfälle | ja, aus eigenem PC + UniFi | Korrelation über mehrere PCs und Etagen | |
| F8 | Latenz-Verteilung, Wiederkehr-Muster | ja, für den eigenen PC | über alle Geräte, ohne Lücken | |
| F9 | Brücke zum Speed-Monitor | ja (als Modul im Speed-Monitor entfällt der Abruf, die Daten liegen im selben Prozess) | | |
| F10 | `home-health` für den Speed-Monitor | entfällt als Modul im Speed-Monitor | im Netz abrufbar | |
| F11 | Benachrichtigungen (Windows, ntfy, Telegram, Gotify, Webhook, Mail) | ja, während die App läuft | rund um die Uhr, Mail-Berichte | |
| F12 | MQTT/Home Assistant | ja, während die App läuft | dauerhaft | |
| — | Geräte-Wächter (IPTV-Box, NAS) | ja, während die App läuft | rund um die Uhr | |
| — | Tachos interner Verkehr (Abschnitt 10) | ja | Verlauf ohne Lücken | |
| F13–F15 | Oberfläche Übersicht, Störungen, Geräte, Netz, Muster, Einstellungen | ja, lokal | Zugriff von anderen Geräten (Browser, Handy) | |
| F16 | CI, Build, Icon | ja | Server-EXE nur, wenn Modul gebaut wird | |
| F17 | Sicherheit (Agent-Token, Login, Zugangsschutz) | entfällt lokal | ja | |
| — | Einbau als Modul in den Speed-Monitor, gemeinsamer `unifi_core` | | | ja |
| — | LAN-Lasttest Agent-zu-Agent | | ja | ja |
| — | Störungsbericht PDF, geführter Selbsttest, Selbstheilung | | | ja |

**Folgen für die Architektur (für spätere Pakete, ändert den laufenden Stand nicht)**
- Collectors, Diagnose, Benachrichtigungen und Brücke dürfen nicht voraussetzen, dass ein HTTP-Server läuft. Sie laufen in einem lokalen Kern, den der Server nur zusätzlich ins Netz stellt.
- Einstellung `server_module_enabled` (Standard aus). Abhängige Schalter sind nur aktivierbar, wenn sie an ist.
- Ein Agent auf einem zweiten PC ist nur mit Server-Modul sinnvoll.

## 12. Kritische Prüfung: Gesamtkonzept mit optionalem Server (27.12.)

Geprüft gegen Marcs Vorgabe und den Stand von PR 16 (`claude/nc2-integration`).

**Was trägt**
- Die Richtung stimmt. Der Speed-Monitor ist eine Store-App für einen PC. Wer NightmareCatcher dort als Modul nutzt, will nicht zuerst einen Server einrichten.
- Lokal gebunden (nur 127.0.0.1) entfallen Admin-Passwort, Agent-Token und Firewall-Freigabe. Das macht den Einstieg viel einfacher.

**Schwachstellen**
1. **Der Kernnutzen hängt am Server.** Die Stärke von NightmareCatcher ist der Vergleich mehrerer Geräte und Etagen, außerdem die Messung, wenn der Ruckler am Fernseher passiert und der PC aus ist. Lokal bleibt die Sicht eines PCs plus UniFi. Das überschneidet sich mit UniFis eigenen Werkzeugen (WiFi Doctor, Time Machine ab Network 10.x). Lokal ist also der Einstieg, der eigentliche Mehrwert kommt mit dem Server-Modul. So muss es auch in Oberfläche und README stehen.
2. **„Nicht aktivierbar“ ist zu grob.** Die meisten Funktionen sind nicht entweder-oder, sondern lokal eingeschränkt: Diagnose ohne Etagenvergleich, Wächter nur, solange die App läuft. Wirklich hart gesperrt gehören nur: zweiter Agent und Befehlskanal, Zugriff von anderen Geräten, Mail-Berichte rund um die Uhr. Alles andere läuft lokal, mit Hinweis „volle Funktion mit Server-Modul“.
3. **Abschnitt 11 war zu teuer gedacht.** Dort steht, die Erkennung müsse ohne HTTP-Server laufen. Das ist unnötig. Die Oberfläche ist eine Web-Oberfläche und braucht ohnehin einen lokalen HTTP-Dienst. PR 16 bindet den Host schon über die Einstellungen (`server/run.py`), die Loops registrieren sich selbst. **Besser:** ein Kern, zwei Rollen.
   - Lokal: derselbe Prozess auf 127.0.0.1, die eigene Messung läuft im Prozess mit (kein separater Agent).
   - Server-Modul: derselbe Kern, offen im Heimnetz, nimmt Agenten an, Zugangsschutz an, Autostart als Dauerdienst.
   - Das ist ein Schalter, kein zweiter Code-Pfad.
4. **Doppelte UniFi-Abfragen.** Mit Server-Modul fragen sonst Server, lokale App und Speed-Monitor alle den Controller ab (Rate-Limit-Probleme gab es schon in v1.2.1). Regel: Ist das Server-Modul an, fragt nur der Server UniFi ab. Lokale Apps holen die Daten vom Server.
5. **Wechsel der Rolle.** Wenn jemand später das Server-Modul einschaltet, liegt die Historie lokal. Festlegen: Die lokale Datenbank wird beim Umschalten einmalig an den Server übertragen oder bleibt lokal lesbar. Sonst geht der Verlauf verloren.
6. **Einbau in den Speed-Monitor ist das größte Risiko.** Ob dessen Desktop-Oberfläche eine Web-Oberfläche einbetten kann, ist nicht geklärt. Wenn nicht, sind P6 bis P8 dort nicht wiederverwendbar. Außerdem ist ein im Netz offener Dauerdienst in einem Store-Paket heikel (Firewall, Hintergrundbetrieb). **Folgerung:** Das Server-Modul bleibt eine eigene EXE. In den Speed-Monitor kommt nur der lokale Teil. Vor dem Einbau mit dem Speed-Monitor-Projekt klären, wie Oberflächen eingebettet werden.
7. **Zwei Agenten-Arten.** Heute gibt es den Agenten (Tkinter) und die lokale Messung. Ohne Server ist die App selbst der Agent. Nicht beides pflegen: Der Agent wird ein schlanker Messdienst ohne eigene Oberfläche, der nur mit Server-Modul gebraucht wird.

**Was das für PR 16 heißt**
- Kein Umbau nötig, um 2.0 fertigzustellen. Die Änderungen sind überschaubar und gehören in ein eigenes Paket nach PR 16: Rollen-Schalter `server_module_enabled` (ab Werk aus, dann Bindung an 127.0.0.1), lokale Messung im Prozess, Sperren und Hinweise in der Oberfläche, Regel „nur ein UniFi-Abfrager“.
- Abschnitt 11 gilt mit der Korrektur aus Punkt 3.

**Empfehlung:** Marcs Vorschlag annehmen, aber das Server-Modul als Rolle desselben Programms bauen, nicht als getrennte Software. Nur drei Dinge hart sperren, alles andere eingeschränkt anbieten. Den Einbau in den Speed-Monitor erst nach Klärung der Oberflächen-Frage planen.
