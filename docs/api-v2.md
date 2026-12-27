# NightmareCatcher 2.0 – API-Vertrag v2

Diese Datei ist die Referenz für alle Pakete (P1–P9). Quelle der Wahrheit sind die
Pydantic-Modelle in `server/nc/api/models.py` und die Endpunkte in
`server/nc/api/ingest.py`, `dashboard.py`, `admin.py` sowie die Platzhalter in
`server/nc/api/_contract.py`. Weicht diese Doku vom Code ab, gilt der Code – bitte
die Abweichung im PR melden.

**Vertragsregel:** Felder dürfen **ergänzt**, aber **nicht umbenannt oder entfernt**
werden. Jede Änderung an `models.py`, `_contract.py` oder dieser Datei gehört als
„Änderungswunsch Basis“ in den PR-Text des Pakets.

---

## 1. Konventionen

| Thema | Regel |
|---|---|
| Zeitstempel | `ts`, `*_ts`, `first_seen`, `last_seen`: Unix-Sekunden als Zahl (float) |
| Raten | `*_bps` in **Bit/s** (nicht Byte/s) |
| Latenzen | `*_ms` in Millisekunden |
| Anteile | `*_pct` / `*_percent` in Prozent (0–100) |
| Übertragungsrate WLAN | `tx_rate_mbps` in Mbit/s, Link-Geschwindigkeit `link_mbps` in Mbit/s |
| Ampel `level` | `ok` \| `warning` \| `critical` \| `unknown` |
| `severity` | `info` \| `warning` \| `critical` |
| Zeitraum `range` | `5m` \| `1h` \| `24h` \| `7d` \| `30d` (Standard `24h`, siehe `nc/core/timerange.py`) |
| Kategorien | nur aus `common/ncommon/categories.py`, abrufbar über `GET /api/v2/meta/categories` |
| Unbekannte Felder in Anfragen | werden ignoriert (`extra="ignore"`), außer beim Bridge-Webhook (`extra="allow"`) |

### Fehlerformate

| Fall | Status | Antwort |
|---|---|---|
| Ungültige Einstellungen (`PUT …/settings`, `POST …/settings/import`) | 422 | `{"detail": "Ungültige Einstellungen", "errors": {"<schlüssel>": "<Meldung>"}}` (Modell `SettingsErrorOut`); bei `_clear` auch für Nicht-Geheimnisse, unbekannte Schlüssel oder `"_clear": "<kein Array>"` (Schlüssel `_clear`) |
| Unbekannter Zeitraum `range` | 422 | `{"detail": "Unbekannter Zeitraum 'x' (erlaubt: 5m, 1h, 24h, 7d, 30d)"}` |
| Validierung des Anfragekörpers (Pydantic/FastAPI) | 422 | FastAPI-Standard: `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` |
| Endpunkt laut Vertrag, aber noch nicht umgesetzt | 501 | `NotImplementedOut` (siehe unten) |
| Admin: kein Passwort vergeben, Zugriff nicht lokal | 403 | `{"detail": "..."}` |
| Admin: Passwort fehlt/falsch · Agent-Token fehlt/falsch | 401 | `{"detail": "..."}` |
| Admin/Agent: zu viele Fehlversuche | 429 | `{"detail": "Zu viele falsche Passwörter. Bitte N s warten."}` bzw. `… Agent-Tokens …`, Header `Retry-After` |
| Schreibende Anfrage von fremder Webseite (Origin/Sec-Fetch-Site) | 403 | `{"detail": "Anfrage von einer fremden Webseite … abgewiesen."}` |
| Anfragekörper zu groß | 413 | `{"detail": "Anfrage zu groß (höchstens N KB)."}` |
| Zu viele offene Agent-Aufträge für ein Gerät | 429 | `{"detail": "Schon 20 offene Aufträge für dieses Gerät."}`, Header `Retry-After` |
| Agent-Auftrag unbekannt oder schon erledigt | 404 | `{"detail": "Auftrag unbekannt oder schon erledigt."}` |

```json
{
  "status": "not_implemented",
  "endpoint": "/api/v2/overview",
  "package": "P3",
  "detail": "Dieser Endpunkt ist im API-Vertrag festgelegt, aber noch nicht umgesetzt."
}
```

Frontend-Pakete entwickeln gegen 501-Antworten mit eigenen Beispieldaten
(`static/dev/fixtures/*.json`, je Paket eine Datei).

---

## 2. Zugangsschutz

Umsetzung: `server/nc/core/auth.py`, Ausbaustufen und lokale Sitzung (2.1, P11):
`server/nc/core/capabilities.py`, `server/nc/core/session.py`, `server/nc/core/access.py`.

### Ausbaustufen (2.1, P11)

Einstellung `server_module_enabled` (Gruppe „Server-Modul“, ab Werk **aus**):

| | Stufe 1 „lokal“ (aus) | Stufe 2 „Server“ (an) |
|---|---|---|
| Bindung | nur `127.0.0.1` | `server.host` aus config.yaml (Standard `0.0.0.0`) |
| Anfragen von anderen Geräten | **403** `{"code": "server_module_off"}` | wie 2.0 (Lesen offen, Admin per Passwort) |
| `/api/*` vom PC selbst | nur mit Sitzungs-Token, sonst **401** `{"code": "session_required"}` | Lesen offen; Admin-Ausnahme nur mit Sitzungs-Token |
| Agenten (`require_agent`) | **409** `server_module_required` | wie 2.0 (optional Agent-Token) |

- Umschalten bindet ohne Programmneustart neu (`server/run.py` prüft alle 2 s
  `capabilities.restart_required()`).
- Bestands-DB (v1.x/2.0) ohne den Schlüssel: Server-Modul wird beim ersten Start
  **eingeschaltet** (war bisher immer ein Server mit Agenten). Neue Installationen
  starten in Stufe 1.
- Der Schlüssel ist gerätebezogen: weder im Export noch im Import.
- Ohne Sitzungs-Token auch in Stufe 1 erreichbar: `/api/ping`, `/api/version`,
  `/api/v2/meta/capabilities`, `/api/v2/home-health` (Karte im Speed-Monitor am
  selben PC), `/api/v2/bridge/webhook` (eigenes Token).

### Lokales Sitzungs-Token (2.1, Regel 4)

Loopback gilt nicht automatisch als vertrauenswürdig. Nur die eigene Oberfläche
bekommt ein Sitzungs-Token:

1. Der Prozess erzeugt beim Öffnen der Oberfläche ein **Start-Token**
   (`session.issue_launch_token()` bzw. `session.launch_url(base)`): einmalig,
   120 s gültig, nur im Speicher.
2. `GET /session/start?launch_token=…` (nur vom PC selbst) setzt das Cookie
   `nc_session` (HttpOnly, SameSite=Strict, 90 Tage) und leitet auf `/` weiter.
   Ungültiges Token: Weiterleitung ohne Cookie.
3. Programme ohne Browser schicken das Geheimnis als Header `X-NC-Session`
   (das eingebettete Fenster aus P15 holt es sich in-process mit
   `session.issue_session()`).

Sitzungs-Geheimnisse liegen nur als SHA-256-Hash in der DB (`ui_session_hashes`,
höchstens 8, das älteste fällt heraus). Wird das Token als **Cookie** geschickt,
braucht eine schreibende Anfrage einen passenden `Origin`-Header oder
`Sec-Fetch-Site: same-origin`, sonst **403** `{"code": "origin_required"}`.

### Admin (`require_admin`)

- **Lokal** (Client-Adresse `127.0.0.1`, `::1` oder `localhost`) ist erlaubt, wenn die
  Anfrage das **lokale Sitzungs-Token** trägt (2.1) – **und nur**, wenn keiner der Proxy-Header `Forwarded`, `X-Forwarded-For`,
  `X-Real-IP` gesetzt ist **und** der `Host`-Header `localhost`, `127.0.0.1` oder
  `[::1]` (beliebiger Port) lautet. Das verhindert DNS-Rebinding: Eine fremde Webseite,
  deren Name auf 127.0.0.1 zeigt, schickt ihren eigenen Namen als `Host` und gilt
  damit nicht als lokal. Das Dashboard am Server-PC daher über
  `http://localhost:<port>` bzw. `http://127.0.0.1:<port>` öffnen (so startet es auch
  das Tray-Symbol).
- **Von anderen Geräten** nur mit Header `X-Admin-Password`, **URL-kodiert**
  (Header erlauben nur ASCII; der Server dekodiert mit `unquote`).
- Ist kein Admin-Passwort vergeben, wird jeder nicht-lokale Zugriff mit **403** abgewiesen.
- Falsches/fehlendes Passwort → **401**. Nach **5 Fehlversuchen in 5 Minuten** je
  Client-Adresse → **429** mit `Retry-After` bis zum Ende des Fensters. Ein richtiges
  Passwort setzt den Zähler zurück. Ein fehlender oder leerer Header ist 401, zählt
  aber **nicht** als Fehlversuch (Neuladen der Seite sperrt nicht).
- Das Passwort liegt nur als PBKDF2-Hash (Schlüssel `admin_password_hash`) in der
  Settings-Tabelle und ist kein Teil von Export/Import.
- `GET /api/v2/admin/status` meldet `password_set`, `local`, `agent_token_set`,
  `session` (gültiges lokales Sitzungs-Token) und `stage` (`local`/`server`).

### Agent-Token (`require_agent`)

- Seit 2.1 nur mit Server-Modul (Funktion `agents`), sonst **409**
  `{"detail": {"code": "server_module_required", "feature": "agents", "message": …}}`.
- Angenommen werden das gemeinsame Token aus der Einstellung `agent_token` **und** die
  eigenen Tokens gekoppelter Agenten (2.1, P13, siehe 5.10). Offen (abwärtskompatibel zu
  v1.x-Agenten) bleiben die Agent-Endpunkte nur, solange es **weder** ein gemeinsames
  Token **noch** einen gekoppelten Agenten gibt. Gemeinsames Token abschalten: Token mit
  `PUT /api/v2/admin/settings` und `{"_clear": ["agent_token"]}` leeren (ein leerer
  String behält das Token, siehe 5.3).
- Der Agent schickt das Token als `X-Agent-Token: <token>` **oder**
  `Authorization: Bearer <token>`. Falsch/fehlend → **401**.
- Falsche Tokens zählen wie falsche Admin-Passwörter (eigener Zähler je
  Client-Adresse): nach **5 Fehlversuchen in 5 Minuten** → **429** mit `Retry-After`.
  Ein fehlendes Token (alter Agent) zählt nicht als Fehlversuch. Der Agent behält
  Meldungen bei 401/403/429 im Zwischenspeicher.
- Geschützt: `POST /api/report`, `GET /api/v2/agent/commands`,
  `POST /api/v2/agent/commands/{command_id}/result`, `POST /api/v2/traceroute`,
  `GET /api/v2/agent/config` (P13).

### Offen

Alle übrigen Endpunkte (Dashboard-Lesepfade, Vertrags-Endpunkte der Pakete) sind ohne
Schutz erreichbar, wie das Dashboard selbst. Der Bridge-Webhook prüft laut Vertrag ein
eigenes Token (`bridge_webhook_token`, P4). `POST /api/v2/agent/commands` braucht seit
2.0 **Admin** (Oberfläche und Agent nutzen ihn nicht; der Marker legt seine Aufträge
serverseitig an).

### Browser-Schutz und Größenlimits (`server/nc/core/security.py`)

- **Origin-Prüfung:** Schreibende Anfragen (`POST`, `PUT`, `PATCH`, `DELETE`) mit
  `Sec-Fetch-Site: cross-site` oder mit einem `Origin`-Header, dessen Host (samt Port)
  nicht dem `Host`-Header (bzw. `X-Forwarded-Host`) entspricht – auch `Origin: null` –
  → **403**. Geprüft wird nur, wenn der Header vorhanden ist; Agenten und der
  Bridge-Webhook schicken keinen und sind nicht betroffen. Lesende Anfragen werden
  nicht geprüft.
- **Clickjacking:** Alle Antworten tragen `X-Frame-Options: DENY`,
  `Content-Security-Policy: frame-ancestors 'none'` und `X-Content-Type-Options: nosniff`.
- **Body-Limit:** schreibende Anfragen höchstens **512 KB**, `POST /api/report`
  höchstens **2 MB** (auch ohne `Content-Length`/chunked) → sonst **413**. Der größte
  gültige Report (50 Messungen, 50 Ereignisse) liegt darunter; der Agent liefert
  Zwischengespeichertes einzeln nach.
- **Feldgrenzen:** `EventIn.detail` und `AgentCommandResultIn.result` höchstens
  4096 Zeichen als JSON; `TracerouteHop.ip` ≤ 64, `host` ≤ 255 Zeichen, `rtt_ms`
  ≤ 10 Werte, höchstens 64 Hops → sonst **422**.
- **Auftrags-Payload** (`POST /api/v2/agent/commands`): je `kind` nur bekannte Felder
  (sonst **422**). `traceroute`: `target` optional, nur IP-Adresse oder Hostname
  (gleiche Regel wie der Agent, `ncommon.hosts.is_valid_target`: Buchstaben, Ziffern,
  `.`, `-`, `:`, nicht mit `-` beginnend), `trigger` optional `mark` | `anomaly` |
  `manual`. `measure_now`: nur `trigger`. Höchstens **20 offene** (nicht erledigte,
  nicht verfallene) Aufträge je Gerät, sonst **429**. Der Agent startet eine
  Traceroute zum selben Ziel nicht doppelt und hält höchstens 8 Traceroutes und
  20 Messaufträge vor.
- **Ping-Ziele:** `ping_target_local`, `ping_target_internet` und die `host`-Felder von
  `watch_targets` werden beim Speichern mit derselben Regel geprüft (422);
  `ncommon.ping` lehnt Ziele mit führendem `-` zusätzlich selbst ab.
- **Zugriffslog:** `?token=…` (und ähnliche Query-Parameter) schreibt der
  uvicorn-Zugriffslog nur als `token=***`.

### Betrieb hinter Proxy oder Portweiterleitung

Läuft auf dem Server-PC selbst ein Reverse-Proxy oder eine Portweiterleitung, die
**keinen** `X-Forwarded-For`-Header setzt, kommen alle Anfragen von `127.0.0.1` – die
Lokal-Ausnahme gilt dann für jeden, der den Proxy erreicht (der `Host`-Header schützt
nur, solange der Proxy ihn nicht auf `localhost` umschreibt). In diesem Fall unbedingt
ein Admin-Passwort setzen und nur Proxys einsetzen, die `X-Forwarded-For` mitschicken;
für die Origin-Prüfung muss der Proxy den ursprünglichen `Host` weiterreichen oder
`X-Forwarded-Host` setzen.

---

## 3. Endpunkt-Übersicht

Spalte **Paket**: **B1** = in der Basis umgesetzt; P2–P7 = vom jeweiligen Paket
umgesetzt (die 501-Platzhalter greifen nur noch, wenn ein Paket-Modul fehlt). Spalte **Schutz**: Admin, Agent (Token, falls
gesetzt) oder offen.

### Ingest und Befehlskanal (`nc/api/ingest.py`)

| Methode | Pfad | Schutz | Paket | Antwort |
|---|---|---|---|---|
| POST | `/api/report` | Agent | B1 | `ReportOut` |
| GET | `/api/v2/agent/commands?device=` | Agent | B1 | `AgentCommandsOut` |
| POST | `/api/v2/agent/commands/{command_id}/result` | Agent | B1 | `StatusOut` |
| POST | `/api/v2/agent/commands` | Admin | B1 | `AgentCommandCreateOut` |
| POST | `/api/v2/traceroute` | Agent | B1 | `TracerouteCreatedOut` |
| GET | `/api/v2/traceroutes?range=&device=` | offen | B1 | `list[TracerouteOut]` |

### Lesen, Basis (`nc/api/dashboard.py`)

| Methode | Pfad | Schutz | Paket | Antwort |
|---|---|---|---|---|
| GET | `/api/ping` | offen | B1 | `{"status": "ok", "ts": …}` |
| GET | `/api/v2/events?range=&severity=&category=&device=&floor=&limit=` | offen | B1 | `list[EventWithRelatedOut]` |
| GET | `/api/v2/unifi/devices` | offen | B1 | `list[UnifiDeviceOut]` |
| GET | `/api/health-summary` | offen | B1 | `HealthSummaryOut` |
| POST | `/api/mark` | offen | B1 | v1-Marker `{"status","ts","event_id","context_count"}` |
| GET | `/api/v2/meta/categories` | offen | B1 | `CategoriesOut` |
| GET | `/api/v2/meta/floors` | offen | B1 | `list[str]` |
| GET | `/api/v2/meta/ui` | offen | P10 | `UiMetaOut` (`{"theme", "explicit"}`: Farbschema-Vorgabe des Servers) |
| GET | `/api/version` | offen | B1 | `VersionOut` |

### Admin (`nc/api/admin.py`)

Jeder Admin-Endpunkt ist unter `/api/v2/admin/...` registriert. Die v1-Aliase
(`/api/settings…`, `/api/admin/…`, `/api/autostart`, `/api/unifi/floor-map`) sind in 2.0 entfernt.

| Methode | Pfad | Schutz | Paket | Antwort |
|---|---|---|---|---|
| GET | `/api/v2/admin/settings` | Admin | B1 | dict aller Einstellungen, Geheimnisse als `true/false` |
| PUT | `/api/v2/admin/settings` | Admin | B1 | wie GET, oder 422 `SettingsErrorOut`; `_clear` leert Geheimnisse |
| GET | `/api/v2/admin/settings/defaults` | offen | B1 | Empfehlungen ohne Geheimnisse |
| GET | `/api/v2/admin/settings/schema` | offen | B1 | `{"groups": {...}, "settings": [...]}` |
| GET | `/api/v2/admin/settings/export` | Admin | B1/P11 | Sicherung **ohne** Geheimnisse (`secrets_omitted`) |
| POST | `/api/v2/admin/settings/export` | Admin | P11 | mit `{"include_secrets": true, "confirm": true}` inkl. Klartext-Geheimnissen; ohne `confirm` 400 |
| POST | `/api/v2/admin/settings/import` | Admin | B1 | `{"success","message"}` oder 422 |
| PUT | `/api/v2/admin/floor-map` | Admin | B1 | `{"status": "ok"}` |
| GET | `/api/v2/admin/autostart` | Admin | B1 | `{"supported","enabled"}` |
| PUT | `/api/v2/admin/autostart` | Admin | B1 | `{"supported","enabled"}` |
| GET | `/api/v2/admin/status` | offen | B1 | `AdminStatusOut` |
| PUT | `/api/v2/admin/password` | Admin | B1 | `ResultOut` |
| GET | `/api/v2/admin/loops` | Admin | B1 | `list[LoopStatus]` |
| POST | `/api/v2/admin/test/mail` | Admin | B1 | `ResultOut` |
| POST | `/api/v2/admin/test/unifi` | Admin | B1 | `UnifiTestOut` (`ResultOut` + `legacy`, `integration`) |

### Ausbaustufe und Sitzung (`nc/api/meta.py`, P11)

| Methode | Pfad | Schutz | Paket | Antwort |
|---|---|---|---|---|
| GET | `/api/v2/meta/capabilities` | offen (auch ohne Sitzung) | P11 | Stufe, Bindung, Funktionsumfang (5.9) |
| GET | `/session/start?launch_token=…` | nur vom PC selbst | P11 | 303 auf `/`, setzt Cookie `nc_session` |
| POST | `/api/v2/meta/setup` | Admin (lokal: Sitzung) | P15 | Zustand des Einrichtungsassistenten (5.10) |
| POST | `/api/v2/meta/ui/open-browser` | nur vom PC selbst mit Sitzung | P15 | `{"success": true}`; 409 `no_desktop` ohne Desktop-Programm |

### Vertrags-Endpunkte der Pakete (`nc/api/_contract.py`, umgesetzt)

| Methode | Pfad | Schutz | Paket | Antwort bei Erfolg |
|---|---|---|---|---|
| GET | `/api/v2/overview` | offen | P3 | `OverviewOut` |
| GET | `/api/v2/incidents?range=&status=open\|closed&limit=` | offen | P3 | `IncidentListOut` |
| GET | `/api/v2/incidents/{incident_id}` | offen | P3 | `IncidentDetailOut` |
| POST | `/api/v2/mark` | offen | P3 | `MarkOut` |
| GET | `/api/v2/patterns?range=` | offen | P3 | `PatternsOut` |
| GET | `/api/v2/latency/distribution?device=&target=&range=` | offen | P3 | `LatencyDistributionOut` |
| GET | `/api/v2/clients` | offen | P7 | `ClientListOut` |
| GET | `/api/v2/clients/{mac}?range=` | offen | P7 | `ClientDetailOut` |
| GET | `/api/v2/topology` | offen | P7 | `TopologyOut` |
| GET | `/api/v2/lan/throughput?range=&scope=uplinks\|all` | offen | P2 | `LanThroughputOut` |
| GET | `/api/v2/lan/throughput/{device_mac}?range=` | offen | P2 | `LanThroughputOut` |
| POST | `/api/v2/bridge/webhook` | Token (P4) | P4 | `StatusOut` |
| GET | `/api/v2/home-health` | offen | P4 | `HomeHealthOut` |

### Ergänzungen der Pakete (nicht in `_contract.py`)

| Methode | Pfad | Schutz | Paket | Antwort |
|---|---|---|---|---|
| GET | `/api/v2/bridge/status` | offen | P4 | siehe 5.7 |
| POST | `/api/v2/bridge/test` | Admin | P4 | siehe 5.7 |
| GET | `/api/v2/notify/status` | Admin | P5 | siehe 5.8 |
| GET | `/api/v2/notify/log?limit=&channel=` | Admin | P5 | siehe 5.8 |
| POST | `/api/v2/notify/test` | Admin | P5 | `ResultOut` |
| POST | `/api/v2/notify/mqtt/publish` | Admin | P5 | `ResultOut` |
| GET | `/api/v2/local/status` | offen | P12 | `LocalStatusOut`, siehe 5.9 |
| GET | `/api/v2/role` | offen | P14 | `RoleOut` (`nc/api/role.py`), siehe 5.12 |
| POST | `/api/v2/role/check` | Admin | P14 | `RoleCheckOut` |
| POST | `/api/v2/role/agent` | Admin | P14 | `RoleOut`, 409 `role_change_refused` |
| GET | `/api/v2/role/discover` | Admin | P17 | `[{name, url, version}]` (mDNS, ca. 3 s; mit Server-Modul leer) |
| POST | `/api/v2/role/standalone` | Admin | P14 | `RoleOut` |
| POST | `/api/v2/role/upload/retry` | Admin | P14 | `RoleOut` |
| GET | `/api/v2/migration/history?source=` | Agent | P14 | `HistoryStatusOut` (`nc/api/migration.py`) |
| POST | `/api/v2/migration/history/batch` | Agent | P14 | `HistoryBatchOut` |
| POST | `/api/v2/migration/history/finish` | Agent | P14 | `HistoryStatusOut` |
| GET | `/api/v2/migration/imports` | offen | P14 | `list[HistoryStatusOut]` |
| GET | `/api/v2/admin/pairing` | Admin | P13 | `PairingStateOut`, siehe 5.10 |
| POST | `/api/v2/admin/pairing/code` | Admin + Server-Modul | P13 | `PairingStateOut` |
| DELETE | `/api/v2/admin/pairing/code` | Admin | P13 | `PairingStateOut` |
| DELETE | `/api/v2/admin/pairing/agents/{id}` | Admin | P13 | `{success, message}` |
| GET | `/api/v2/pairing/info` | offen, Server-Modul | P13 | `PairingInfoOut` |
| POST | `/api/v2/pairing/claim` | offen, Server-Modul, Ratenbremse | P13 | `ClaimOut` |
| GET | `/api/v2/agent/config` | Agent | P13 | `AgentConfigOut` |

Ein Paket füllt einen Endpunkt, indem es ihn in seiner eigenen Router-Datei mit
**derselben Methode und demselben Pfad** anlegt und das Modell aus `models.py` als
`response_model` nutzt. `app.py` hängt den 501-Platzhalter dann nicht mehr an (siehe
`docs/architektur.md`). `_contract.py` muss dafür nicht geändert werden.

---

## 4. Befehlskanal Server → Agent

Der Agent baut nie eine eingehende Verbindung auf; er holt Aufträge ab.

1. **Auftrag anlegen:** `POST /api/v2/agent/commands` mit
   `{"device_name": "...", "kind": "traceroute" | "measure_now", "payload": {...}}`
   → `{"id": 17}`. Serverseitig auch direkt über `repo_agent_commands.create()`
   (z. B. P3 beim Marker).
2. **Abholen:** Der Agent bekommt offene Aufträge auf zwei Wegen, beide markieren
   sie als abgeholt (`picked_ts`):
   - in der Antwort auf `POST /api/report` im Feld `commands`,
   - über `GET /api/v2/agent/commands?device=<device_name>`.
   Nicht abgeholte Aufträge verfallen nach **600 s** (`repo_agent_commands.EXPIRE_SECONDS`).
   Ein abgeholter Auftrag wird nicht erneut ausgeliefert.
3. **Ergebnis melden:**
   - allgemein: `POST /api/v2/agent/commands/{id}/result` mit
     `{"device_name": "...", "result": {...}}` → `{"status": "ok"}`; 404, wenn
     der Auftrag unbekannt, schon erledigt oder für ein anderes Gerät ist;
   - bei Traceroute: `POST /api/v2/traceroute` mit `"trigger": "command"` und
     `"command_id": <id>`. Der Server speichert die Traceroute und schließt den
     Auftrag mit `result = {"traceroute_id": <neue id>}`.

`payload` ist im Modell ein `dict`; festgelegt sind diese Inhalte (alle Felder
optional; `POST /api/v2/agent/commands` lehnt andere Felder und ungültige Werte mit
422 ab, siehe 2.; unbekannte Felder ignoriert der Agent):

| `kind` | `payload` | Wer legt an | Was der Agent tut | Ergebnis |
|---|---|---|---|---|
| `traceroute` | `{"target": "<Host/IP>", "trigger": "mark" \| "anomaly" \| "manual"}` | P3: Marker (`mark`), neuer Störungsfall (`anomaly`, je Gerät höchstens alle 15 min, Schalter `traceroute_auto`); Admin/Skript über `POST /api/v2/agent/commands` | Traceroute zu `target`; ohne `target` zum ersten Internet-Ziel des Agenten. Ungültiges Ziel → Ergebnis `{"ok": false, "error": "Ungültiges Ziel"}`; läuft zum Ziel schon eine Traceroute oder ist die Warteschlange voll → `{"ok": false, "error": "Traceroute läuft bereits oder Warteschlange voll"}` | `POST /api/v2/traceroute` mit `"trigger": "command"` und `"command_id"`; der Server schließt den Auftrag mit `{"traceroute_id": <id>}` |
| `measure_now` | `{}` bzw. `{"trigger": "mark"}` | P3: Marker | sofort einen Messdurchlauf starten (Report wie sonst) | `POST /api/v2/agent/commands/{id}/result` mit `{"ok": <Report angekommen>, "report_ts", "events", "measurements"}` (Anzahl Ereignisse/Messungen des Durchlaufs, siehe `agent/README.md`) |

Unbekannte `kind`-Werte beantwortet der Agent mit `{"ok": false, "error": "Unbekannter Auftrag '<kind>'"}`.
`trigger` dient nur der Anzeige („Marker“, „Auffälligkeit“) und wird nicht ausgewertet.

---

## 5. Endpunkte im Detail

### 5.1 Ingest

#### `POST /api/report` (Agent)

Abwärtskompatibel zu v1.x-Agenten; alle WLAN-Felder ab 2.0 sind optional.

Verhalten:
- `device_name`, `floor` und `ts` sind Pflichtfelder; `ts` weiter als 300 s in der
  Zukunft oder `≤ 0` → Serverzeit. Je Messung sind `target_label`, `target_ip`, `sent`,
  `received` Pflicht.
- Je Messung eine Zeile in `measurements`; `received` wird auf `sent` gekappt,
  `loss_percent` berechnet der Server. Die WLAN-Felder werden an jede Messzeile
  gehängt.
- Ist `mac` gesetzt: Client in `clients` anlegen/aktualisieren (`name` =
  `device_name`, `is_wired` aus `connection_type` ∈ `lan|ethernet|kabel`); sind
  `rssi_dbm` oder `bssid` gesetzt, zusätzlich ein `client_samples`-Eintrag mit
  `source = "agent"`.
- `events` werden nur gespeichert, wenn die Einstellung `monitor_agents` an ist;
  Quelle `agent`. Erlaubte Kategorien: `packet_loss`, `jitter`, `disconnect`,
  `wifi_signal`, `traceroute` (`AGENT_CATEGORIES`), alles andere → 422.
- `agent_version` wird angenommen, aber derzeit nicht gespeichert.
- `device_id` (ab 2.1, optional, ≤ 40 Zeichen): feste Geräte-ID des PCs
  (`nc1-` + 24 Hex, `ncommon.measure.device_id`). Misst der Server denselben PC gerade
  selbst (5.9) und deckt `ts` schon ab, antwortet er `{"status": "duplicate", "commands": []}`
  und speichert **nichts**; der Agent zeigt dann „Server misst diesen PC“ und holt keine
  Aufträge ab. Aufträge an den Namen dieses Agenten (z. B. ein Marker im Agent-Fenster)
  arbeitet ab dann die Messung im Server-Prozess ab (bis 10 min nach dem letzten Report).
  Reports mit `ts` vor dem ersten eigenen Durchlauf (nachgeliefert nach einem
  Server-Ausfall) werden normal gespeichert.
  Ohne `device_id` (Agenten bis 2.0) gibt es diese Prüfung nicht.
- Antwort enthält offene Aufträge (siehe Abschnitt 4).

Grenzen: `device_name` 1–80 Zeichen, `floor` ≤ 40, höchstens 50 Messungen und 50
Ereignisse je Report, `sent`/`received` 0–10 000, `wlan_signal_percent` 0–100,
`rssi_dbm` −120–0, `band` ≤ 10 Zeichen (`2.4` | `5` | `6`), `bssid`/`mac` ≤ 17.

```json
{
  "device_name": "PC-Wohnzimmer",
  "floor": "EG",
  "ts": 1766500000.0,
  "connection_type": "wlan",
  "wlan_signal_percent": 78,
  "wlan_channel": 36,
  "rssi_dbm": -61,
  "band": "5",
  "bssid": "aa:bb:cc:dd:ee:01",
  "tx_rate_mbps": 866.7,
  "mac": "11:22:33:44:55:66",
  "agent_version": "v2.0.0",
  "measurements": [
    {"target_label": "Gateway", "target_ip": "192.168.1.1", "sent": 10, "received": 10,
     "avg_latency_ms": 3.2, "jitter_ms": 0.8},
    {"target_label": "Internet", "target_ip": "1.1.1.1", "sent": 10, "received": 9,
     "avg_latency_ms": 18.4, "jitter_ms": 4.1}
  ],
  "events": [
    {"severity": "warning", "category": "packet_loss",
     "message": "10 % Paketverlust zu Internet", "detail": {"target": "Internet"}}
  ]
}
```

Antwort `ReportOut`:

```json
{
  "status": "ok",
  "commands": [
    {"id": 17, "kind": "traceroute", "payload": {}, "created_ts": 1766499990.5}
  ]
}
```

#### `GET /api/v2/agent/commands?device=` (Agent)

Query: `device` (Pflicht, 1–80 Zeichen) = `device_name` des Agenten.

```json
{
  "commands": [
    {"id": 18, "kind": "measure_now", "payload": {}, "created_ts": 1766500012.0}
  ]
}
```

#### `POST /api/v2/agent/commands/{command_id}/result` (Agent)

Body `AgentCommandResultIn`: `{"device_name": "PC-Wohnzimmer", "result": {"ok": true}}`
(`result` frei, optional). Antwort `{"status": "ok"}` oder 404.

#### `POST /api/v2/agent/commands` (Admin)

Body `AgentCommandCreateIn`: `device_name`, `kind` (`traceroute` | `measure_now`,
andere Werte → 422), `payload` (dict, je `kind` geprüft, siehe 2.). Antwort `{"id": 19}`;
429 bei 20 offenen Aufträgen für das Gerät.

#### `POST /api/v2/traceroute` (Agent)

Body `TracerouteIn`. `trigger`: `anomaly` (Standard) | `command` | `manual`. Höchstens
64 Hops, `hop` 1–64, `ip` ≤ 64 und `host` ≤ 255 Zeichen, `rtt_ms` ≤ 10 Werte. `rtt_ms` je Versuch, `null` = Zeitüberschreitung. `ts` wie beim
Report (fehlend/Zukunft → Serverzeit). Der Server speichert die Traceroute, schließt
bei `command_id` den Auftrag und erzeugt ein Ereignis (Quelle `agent`, Kategorie
`traceroute`, Severity `info`, `detail = {"traceroute_id", "trigger"}`).
`device_id` wie beim Report: Auffälligkeits-Traceroutes (ohne `command_id`) eines
separaten Agenten auf dem selbst gemessenen Server-PC werden mit `{"id": 0}` angenommen,
aber nicht gespeichert.

```json
{
  "device_name": "PC-Wohnzimmer",
  "target": "1.1.1.1",
  "trigger": "command",
  "ts": 1766500020.0,
  "command_id": 17,
  "hops": [
    {"hop": 1, "ip": "192.168.1.1", "host": "unifi.localdomain", "rtt_ms": [1.1, 0.9, 1.0]},
    {"hop": 2, "ip": null, "host": null, "rtt_ms": [null, null, null]},
    {"hop": 3, "ip": "1.1.1.1", "host": "one.one.one.one", "rtt_ms": [14.2, 13.8, 15.0]}
  ]
}
```

Antwort `TracerouteCreatedOut`: `{"id": 42}`

#### `GET /api/v2/traceroutes?range=&device=`

Query: `range` (Standard `24h`), `device` optional. Neueste zuerst. Liste von
`TracerouteOut` (`id`, `ts`, `device_name`, `target`, `trigger`, `hops`).

### 5.2 Lesen (Basis)



- **`GET /api/v2/events`** – gefilterte Ereignisliste, neueste zuerst. Query: `range`
  (Standard `24h`), `severity` und `category` kommagetrennt, `device`, `floor`,
  `limit` (1–2000, Standard 500).
- **`GET /api/v2/unifi/devices`** – letzter Stand je UniFi-Gerät (`UnifiDeviceOut`)
  mit Etage aus der Zuordnung (`floor_source`: `auto` | `manual`).

- **`GET /api/health-summary`** – schlechtester Zustand über alle überwachten Bereiche
  (Live-Werte und Ereignisse der letzten 15 min), höchstens 6 Gründe; `unknown`, wenn
  noch keine Daten da sind.



- **`POST /api/mark`** – v1-Marker (`{"note": "..."}`), erzeugt ein `user_marker`-Ereignis.
  Der 2.0-Marker mit Analyse ist `POST /api/v2/mark` (P3).
- **`GET /api/version`** – `VersionOut` (`current`, `latest`, `update_available`, `release_url`).
- **`GET /api/v2/meta/floors`** – `["Keller", "EG", "1.OG", "2.OG"]`.
- **`GET /api/v2/meta/ui`** – `{"theme": "radler|unifi|hell|…", "explicit": true|false}`, Vorgabe des Servers, wenn der Browser kein eigenes Farbschema gewählt hat. `explicit` ist nur `true`, wenn das Farbschema von der Empfehlung abweicht (manuell geändert); bei `false` folgt die Oberfläche dem Systemschema (hell → „hell“, sonst „unifi“). Ein ausdrücklich auf die Empfehlung („unifi“) gesetzter Wert gilt als „folgt Empfehlung“ und damit als nicht ausdrücklich.

Entfernt in 2.0 (nur von der alten Übersicht genutzt): `/api/status`, `/api/events`, `/api/unifi/devices`, `/api/floors`, `/api/gateway/health`, `/api/server-pings`, `/api/history`, `/api/heatmap`, `/api/speedtest`, `/api/unifi/throughput`. Gegenstücke: `/api/v2/events`, `/api/v2/unifi/devices`, `/api/v2/meta/floors`, `/api/v2/overview`, `/api/v2/patterns`, `/api/v2/lan/throughput`.

#### `GET /api/v2/meta/categories`

Alle Kategorien, Severities, Bereiche und Quellen aus `ncommon/categories.py`
(gekürzt):

```json
{
  "categories": {
    "packet_loss": {"label": "Paketverlust", "area": "agents", "toggle": "monitor_agents"},
    "lan_saturation": {"label": "LAN-Auslastung", "area": "lan", "toggle": "monitor_lan_throughput"},
    "diagnosis": {"label": "Diagnose", "area": "system", "toggle": null}
  },
  "severities": {"critical": "KRITISCH", "warning": "Warnung", "info": "Hinweis"},
  "areas": {"agents": "Agenten", "lan": "LAN", "wlan": "WLAN", "gateway": "Gateway",
            "internet": "Internet-Kontext", "system": "System", "user": "Nutzer"},
  "sources": {"agent": "Agent", "server": "Server", "unifi": "UniFi", "user": "Nutzer",
              "diagnosis": "Diagnose", "bridge": "Speed-Monitor", "system": "System"}
}
```

Kategorien seit P10 (Paket A1):

| Kategorie | Label | Bereich | Schalter | Herkunft |
|---|---|---|---|---|
| `internet_ping_timeout` | Internet-Ping: Ausfall | `internet` | `monitor_ping` | Dauerping des Servers zum festen Internet-Ziel |
| `internet_ping_latency` | Internet-Ping: Latenz | `internet` | `monitor_ping` | dto., Latenzspitze (`detail.rtt_ms`) |
| `port_speed` | Link-Geschwindigkeit gefallen | `lan` | `monitor_ports` | Infrastruktur-Port, z. B. 1000 → 100 Mbit/s (`detail.port_idx`, `from_mbps`, `to_mbps`, `uplink`) |

`ping_timeout`/`ping_latency` meldet der Dauerping nur noch für das Gateway.
Ältere Ereignisse (vor dem Update) können das Internet-Ziel noch unter
`ping_*` tragen (Text „Dauerping zu Internet (…)“). Den Geschwindigkeitsabfall
meldete P2 vorher als `port_errors` mit `detail.kind = "speed_drop"`.

### 5.3 Admin

- **Einstellungen lesen/schreiben:** `PUT` nimmt ein Teil-Objekt. Jeder bekannte
  Schlüssel wird gegen `nc/settings/schema.py` geprüft (alles oder nichts);
  unbekannte Schlüssel werden ignoriert. `null` oder `""` bedeutet „nicht ändern“
  (leere Eingabe überschreibt weder Empfehlung noch Passwort). Geheimnisse
  (`secret=True`) erscheinen in Antworten nur als `true/false`.
- **Geheimnisse leeren (`_clear`):** Weil `""` „behalten“ heißt, wird ein Geheimnis
  ausdrücklich entfernt:

  ```json
  {"theme": "hell", "_clear": ["agent_token", "unifi_api_key"]}
  ```

  Erlaubt sind nur Geheimnis-Schlüssel (`secret=True` im Schema: `unifi_password`,
  `unifi_api_key`, `bridge_webhook_token`, `notify_ntfy_token`,
  `notify_telegram_bot_token`, `notify_gotify_token`, `mail_password`, `mqtt_password`,
  `agent_token`). Ein anderer oder unbekannter Schlüssel, ein Schlüssel, der im selben
  Aufruf zugleich einen neuen Wert bekommt, oder ein ungültiger anderer Wert → 422,
  es wird nichts gespeichert. Der geleerte Schlüssel folgt danach wieder der
  Empfehlung (leer); ein geleertes `agent_token` schaltet den Agent-Schutz ab. Das
  Admin-Passwort ist kein Setting: es wird über `PUT …/password` mit leerem Passwort
  entfernt.
- **`settings/schema`** liefert `{"groups": {key: label}, "settings": [{key, type,
  default, group, label, secret, threshold, advanced, choices, min, max, unit, help}]}`;
  bei Geheimnissen ist `default` immer `false`. Grundlage der neuen
  Einstellungen-Seite (P8).
- **Export** `{"nightmarecatcher_settings": {...}, "floor_map": {mac: {"floor", "source"}},
  "secrets_included", "secrets_omitted", "exported_at", "app_version"}`. Per `GET` ohne
  Geheimnisse (`secrets_omitted` nennt die gesetzten Schlüssel); Klartext nur per `POST`
  mit `{"include_secrets": true, "confirm": true}` (2.1, Regel 4). `server_module_enabled`
  ist nie enthalten und wird beim Import ignoriert.
  **Import** nimmt dasselbe Format; nur bekannte Schlüssel werden übernommen.
- **`floor-map`**: `{mac: floor}` – setzt Etagen manuell (`source = "manual"`);
  `null`/`""` speichert „bewusst nicht zugeordnet“ (übersteuert die Automatik).
- **`password`**: `{"password": "..."}`, mindestens 6 Zeichen; leer entfernt das Passwort.
- **`loops`**: Zustand aller Hintergrund-Loops (`LoopStatus`: `name`, `module`,
  `running`, `restarts`, `last_error`, `last_error_ts`).
- **`test/mail`**, **`test/unifi`**: Verbindungstest mit den übergebenen (sonst
  gespeicherten) Werten. Gespeicherte Passwörter gehen nur an den gespeicherten
  Server/Nutzer. UniFi-Test höchstens alle 30 s.
- **`test/unifi`** prüft getrennt die alte API (Login mit `unifi_username`/`unifi_password`)
  und, wenn ein API-Key vorliegt (`unifi_api_key` im Body oder gespeichert – der
  gespeicherte nur für die gespeicherte Controller-URL), die Integration API
  (`IntegrationClient.get_devices()`). Fehlen die Zugangsdaten eines Teils, ist er
  `skipped`. `success` = alle geprüften Teile erfolgreich und mindestens einer geprüft.

  ```json
  {
    "success": false,
    "message": "Alte API: Verbindung erfolgreich, 7 Gerät(e) gefunden. · API-Key: Integration API fehlgeschlagen: API-Key abgelehnt (HTTP 401) …",
    "legacy": {"success": true, "message": "Verbindung erfolgreich, 7 Gerät(e) gefunden.", "skipped": false},
    "integration": {"success": false, "message": "Integration API fehlgeschlagen: …", "skipped": false}
  }
  ```

  Bei der 30-s-Sperre sind `legacy` und `integration` `null`.

### 5.4 Übersicht und Störungen (P3)

#### `GET /api/v2/overview`

```json
{
  "ts": 1766500100.0,
  "diagnosis": {
    "level": "warning",
    "text": "Wahrscheinlich: AP 1.OG überlastet (Kanalauslastung 88 %)",
    "cause_rule": "wifi_congestion_ap",
    "confidence": 0.72,
    "since_ts": 1766499500.0,
    "affected": ["AP 1.OG", "PC-Wohnzimmer"],
    "evidence": [
      {"kind": "metric", "text": "Kanalauslastung 5 GHz", "event_id": null,
       "ts": 1766500080.0, "value": 88.0, "unit": "%"},
      {"kind": "event", "text": "Paketverlust bei PC-Wohnzimmer", "event_id": 812,
       "ts": 1766500050.0, "value": null, "unit": null}
    ],
    "incident_id": 31
  },
  "areas": [
    {"area": "agents", "label": "Agenten", "level": "warning", "reason": "1 Gerät mit Paketverlust"},
    {"area": "lan", "label": "LAN", "level": "ok", "reason": null},
    {"area": "wlan", "label": "WLAN", "level": "warning", "reason": "AP 1.OG ausgelastet"},
    {"area": "gateway", "label": "Gateway", "level": "ok", "reason": null},
    {"area": "internet", "label": "Internet-Kontext", "level": "unknown", "reason": "keine Daten vom Speed-Monitor"}
  ],
  "open_incidents": [
    {"id": 31, "opened_ts": 1766499500.0, "closed_ts": null, "status": "open",
     "title": "WLAN 1.OG ausgelastet", "cause_rule": "wifi_congestion_ap", "confidence": 0.72,
     "scope": {"floor": "1.OG", "aps": ["aa:bb:cc:dd:ee:01"]}, "event_count": 6}
  ],
  "floors": [
    {"floor": "EG", "level": "ok", "devices": 3, "problems": 0, "reason": null},
    {"floor": "1.OG", "level": "warning", "devices": 2, "problems": 1, "reason": "AP 1.OG ausgelastet"}
  ]
}
```

`areas[].area` ist fest: `agents` | `lan` | `wlan` | `gateway` | `internet`.
`evidence[].kind`: `event` | `metric` | `traceroute` | `rule`.

#### `GET /api/v2/incidents?range=&status=`

`IncidentListOut` = `{"items": [IncidentSummary, ...], "total": n}`, neueste zuerst.
Query: `range` (Standard `24h`), `status` optional `open` | `closed` (sonst 422),
`limit` 1–1000 (Standard 200); `total` = Anzahl der gelieferten Einträge.

`IncidentSummary.level` (`ok` | `warning` | `critical`, Ergänzung P10): geschlossen →
`ok`; offen → Stufe des Befunds (`scope.level` bzw. `scope.severity`, sonst `warning`),
`critical`, sobald dem Fall ein kritisches Ereignis zugeordnet ist; ein kritischer
Befund mit Sicherheit unter 0,6 („Möglicherweise“) bleibt `warning`. Gilt auch für
`OverviewOut.open_incidents` und `IncidentDetailOut`.

Die Schwellen der Störungsfälle sind Einstellungen: `diagnosis_min_confidence`
(Standard 0,4, ab hier wird ein Fall geöffnet) und `incident_close_after_seconds`
(Standard 600, so lange muss der Befund fehlen, bis der Fall schließt; Marker-Fälle
mindestens 900 s).

#### `GET /api/v2/incidents/{incident_id}`

`IncidentDetailOut` = alle Felder von `IncidentSummary` plus `diagnosis`, `events`,
`traceroutes`:

```json
{
  "id": 31,
  "opened_ts": 1766499500.0,
  "closed_ts": null,
  "status": "open",
  "title": "WLAN 1.OG ausgelastet",
  "cause_rule": "wifi_congestion_ap",
  "confidence": 0.72,
  "scope": {"floor": "1.OG", "aps": ["aa:bb:cc:dd:ee:01"]},
  "event_count": 2,
  "diagnosis": {
    "level": "warning", "text": "Wahrscheinlich: AP 1.OG überlastet", "cause_rule": "wifi_congestion_ap",
    "confidence": 0.72, "since_ts": 1766499500.0, "affected": ["AP 1.OG"],
    "evidence": [{"kind": "rule", "text": "Kanalauslastung > 85 % und Verlust bei Clients dieses AP",
                  "event_id": null, "ts": null, "value": null, "unit": null}],
    "incident_id": 31
  },
  "events": [
    {"id": 810, "ts": 1766499500.0, "source": "unifi", "severity": "warning", "category": "wifi_congestion",
     "device_name": "AP 1.OG", "floor": "1.OG", "message": "Kanalauslastung 5 GHz 88 %", "detail": null},
    {"id": 812, "ts": 1766500050.0, "source": "agent", "severity": "warning", "category": "packet_loss",
     "device_name": "PC-Wohnzimmer", "floor": "EG", "message": "10 % Paketverlust zu Internet",
     "detail": {"target": "Internet"}}
  ],
  "traceroutes": [
    {"id": 42, "ts": 1766500020.0, "device_name": "PC-Wohnzimmer", "target": "1.1.1.1", "trigger": "command",
     "hops": [{"hop": 1, "ip": "192.168.1.1", "host": null, "rtt_ms": [1.1, 0.9, 1.0]}]}
  ]
}
```

#### `POST /api/v2/mark`

Marker „Jetzt ruckelt es“ mit Analyse-Schnappschuss. Body `MarkIn`:
`{"note": "Videocall hängt", "device_name": "PC-Wohnzimmer"}` (`note` ≤ 200,
`device_name` optional ≤ 80). Antwort `MarkOut`:

```json
{
  "status": "ok",
  "ts": 1766500100.0,
  "event_id": 815,
  "context_count": 4,
  "incident_id": 31,
  "commands": [19]
}
```

`commands` = IDs der angestoßenen Agent-Aufträge. Je Ziel-Agent entstehen zwei
Aufträge: `measure_now` mit `{"trigger": "mark"}` und `traceroute` mit
`{"target": <schlechtestes Internet-Ziel des Agenten bzw. ping_target_internet>, "trigger": "mark"}`
(ohne Cooldown). Ziel-Agenten:

- `device_name` ist ein bekannter Agent → nur dieser (ist er gerade still, liegen die
  Aufträge bereit, bis er meldet oder sie nach 600 s verfallen);
- kein `device_name` → die aktiven Agenten, auffällige zuerst, höchstens 5;
- unbekannter `device_name` → dieser Name **und** die aktiven Agenten (meist ein
  neuer Agent, der den Marker selbst setzt).

Der Agent wertet nur aus, ob `commands` leer ist: leer (oder älterer Server) → er
misst die Traceroute selbst (Auslöser `manual`); sonst holt er die Aufträge mit dem
nächsten Report ab.

#### `GET /api/v2/patterns?range=`

Query: `range` (Standard **`7d`**). `PatternsOut`: `range`, `heatmap` (`HeatmapOut`: `days`, `cells[Wochentag Mo=0][Stunde 0..23]`,
`total`, `max`), `patterns` (`PatternItem`: `text`, `weekdays`, `hour_from`,
`hour_to`, `floor`, `band`, `category`, `occurrences`, `confidence`).

#### `GET /api/v2/latency/distribution?device=&target=&range=`

`LatencyDistributionOut`: `device`, `target`, `range`, `count`, `p50_ms`, `p95_ms`,
`p99_ms`, `max_ms`, `loss_percent`, `histogram` (`[{"le_ms": obere Grenze, "count"}]`).

### 5.5 Geräte und Netz (P7)

#### `GET /api/v2/clients`

`ClientListOut` = `{"items": [ClientSummary, ...]}`.

#### `GET /api/v2/clients/{mac}?range=`

```json
{
  "client": {
    "mac": "11:22:33:44:55:66", "name": "PC-Wohnzimmer", "ip": "192.168.1.42",
    "is_wired": false, "is_agent": true,
    "ap_mac": "aa:bb:cc:dd:ee:01", "ap_name": "AP 1.OG",
    "switch_mac": null, "switch_name": null, "switch_port": null,
    "floor": "EG", "first_seen": 1765000000.0, "last_seen": 1766500090.0, "is_known": true,
    "rssi": -61, "band": "5", "latency_p95_ms": 21.5, "level": "ok"
  },
  "range": "24h",
  "samples": [
    {"ts": 1766500000.0, "rssi": -61, "channel": 36, "band": "5", "bssid": "aa:bb:cc:dd:ee:01",
     "tx_rate_mbps": 866.7, "source": "agent"}
  ],
  "latency": [
    {"device": "PC-Wohnzimmer", "target": "Internet", "range": "24h", "count": 1440,
     "p50_ms": 15.2, "p95_ms": 21.5, "p99_ms": 48.0, "max_ms": 130.0, "loss_percent": 0.4,
     "histogram": [{"le_ms": 10, "count": 120}, {"le_ms": 20, "count": 1180}, {"le_ms": 50, "count": 132},
                   {"le_ms": 200, "count": 8}]}
  ],
  "roams": [
    {"ts": 1766490000.0, "from_ap": "AP EG", "to_ap": "AP 1.OG"}
  ],
  "events": []
}
```

`samples[].source`: `agent` | `unifi`.

#### `GET /api/v2/topology`

Netzplan als flache Knotenliste mit `parent` (Gateway → Switches → APs → Clients).
`id` = MAC oder `agent:<name>`; `type`: `gateway` | `switch` | `ap` | `client` |
`agent` | `unknown`.

```json
{
  "ts": 1766500100.0,
  "nodes": [
    {"id": "aa:bb:cc:00:00:01", "name": "UDM Pro", "type": "gateway", "parent": null, "port": null,
     "floor": "Keller", "level": "ok", "utilization_pct": null, "detail": {}},
    {"id": "aa:bb:cc:00:00:02", "name": "Switch EG", "type": "switch", "parent": "aa:bb:cc:00:00:01",
     "port": 2, "floor": "EG", "level": "ok", "utilization_pct": 12.5, "detail": {"model": "USW-Lite-8-PoE"}},
    {"id": "aa:bb:cc:dd:ee:01", "name": "AP 1.OG", "type": "ap", "parent": "aa:bb:cc:00:00:02",
     "port": 5, "floor": "1.OG", "level": "warning", "utilization_pct": 3.1, "detail": {}},
    {"id": "agent:PC-Wohnzimmer", "name": "PC-Wohnzimmer", "type": "agent", "parent": "aa:bb:cc:dd:ee:01",
     "port": null, "floor": "EG", "level": "ok", "utilization_pct": null, "detail": {}}
  ]
}
```

`utilization_pct` ist im Modell nicht näher festgelegt; laut Konzept (Abschnitt 10)
dient es dazu, die Topologie-Linien nach Auslastung einzufärben (Quelle:
`lan_throughput`, Uplink des Knotens).

**Kennzahlen in `detail` (Infrastruktur-Knoten):** Gateway, Switch, AP und `unknown`
tragen immer die folgenden Schlüssel; fehlt die Quelle, ist der Wert `null`
(die Oberfläche zeigt dann „–“).

| Feld | Quelle | Bedeutung |
|---|---|---|
| `channel_util_pct` | `radio_table_stats[].cu_total` | höchste Kanalauslastung über alle Funkbänder (%), Werte < 0 werden ignoriert |
| `ports_up` | `port_table[].up` | Anzahl verbundener Ports |
| `ports_total` | `port_table` | Anzahl Ports |
| `cpu` | `system-stats.cpu` (Gateway ersatzweise letzter Gateway-Abruf) | CPU-Auslastung (%) |
| `mem` | `system-stats.mem` (Gateway ersatzweise letzter Gateway-Abruf) | Speicher-Auslastung (%) |

Die Werte stammen aus dem letzten UniFi-Abruf und liegen nur im Speicher
(`state.device_stats`); nach einem Neustart sind sie bis zum nächsten Abruf `null`.
Die Integration API liefert keine Funkwerte (`channel_util_pct` bleibt `null`).

### 5.6 Interner Durchsatz (P2)

Tachos für Switches, Ports und APs im Heimnetz. WAN-Durchsatz liegt beim Speed-Monitor.

#### `GET /api/v2/lan/throughput?range=&scope=`

Query: `range` (Standard `24h`), `scope` = `uplinks` (Standard, nur Geräte-Uplinks) |
`all` (zusätzlich aktive Ports). `source`: `legacy` (alte API `stat/device`) |
`integration` (Integration API, nur Uplinks) | `none`. `port_idx: null` = Uplink des
Geräts. `history` höchstens 120 Punkte. Auslastung = `max(rx_bps, tx_bps) / (link_mbps · 10⁶) · 100`
(siehe `repo_lan_throughput.utilization_pct`); ohne `link_mbps` ist
`utilization_pct = null`. Ampel nach `lan_util_warn_pct` / `lan_util_crit_pct`.

- **Sortierung:** Geräte nach Name (ohne Name nach MAC, Groß-/Kleinschreibung egal),
  je Gerät zuerst der Uplink (`port_idx: null`), dann die Ports aufsteigend.
- **Veraltete Werte:** Gilt ein Wert als veraltet (älter als
  `max(120 s, 4 × unifi_poll_interval_seconds)`), bleiben **Uplinks** mit ihren
  letzten Werten in der Liste, aber mit `level: "unknown"`; **Ports** fallen ganz weg
  (nicht mehr aktiv, getrennt oder Gerät weg).
- `source` = `none`, wenn es keine Werte gibt.
- Beim Gerät-Endpunkt: unbekannte MAC ohne Werte → 404.

```json
{
  "ts": 1766500100.0,
  "source": "legacy",
  "items": [
    {"device_mac": "aa:bb:cc:00:00:02", "device_name": "Switch EG", "device_type": "usw",
     "floor": "EG", "port_idx": null, "port_name": "Uplink", "is_uplink": true,
     "link_mbps": 1000, "rx_bps": 125000000, "tx_bps": 18000000,
     "utilization_pct": 12.5, "level": "ok",
     "history": [{"ts": 1766500000.0, "rx_bps": 118000000, "tx_bps": 17500000},
                 {"ts": 1766500030.0, "rx_bps": 125000000, "tx_bps": 18000000}]},
    {"device_mac": "aa:bb:cc:dd:ee:01", "device_name": "AP 1.OG", "device_type": "uap",
     "floor": "1.OG", "port_idx": null, "port_name": "Uplink", "is_uplink": true,
     "link_mbps": null, "rx_bps": 4000000, "tx_bps": 31000000,
     "utilization_pct": null, "level": "unknown", "history": []}
  ]
}
```

#### `GET /api/v2/lan/throughput/{device_mac}?range=`

Gleiches Schema (`LanThroughputOut`), alle aktiven Ports dieses Geräts plus Uplink.

### 5.7 Brücke zum Speed-Monitor (P4)

#### `POST /api/v2/bridge/webhook`

Empfängt den Webhook des Speed-Monitors. Geschützt durch das Token aus der
Einstellung `bridge_webhook_token`. Das Token geht auf **eine** dieser Arten mit:

1. Header `X-NC-Token: <token>` (empfohlen)
2. Header `Authorization: Bearer <token>`
3. Query `?token=<token>`, z. B. `http://<nc-server>:8000/api/v2/bridge/webhook?token=<token>`
   (für Absender, bei denen sich nur die URL einstellen lässt)

Antworten: ohne gesetztes Token `403` (Empfang aus), falsches/fehlendes Token
`401`, nach 10 Fehlversuchen in 5 min `429` (Header `Retry-After`), Body kein
JSON-Objekt `422`, Body über 64 KB `413`.

Body `BridgeWebhookIn`, zusätzliche Felder sind erlaubt:

```json
{
  "title": "WAN langsam",
  "message": "Download 120 Mbit/s statt 1000 Mbit/s",
  "wan": "WAN1",
  "level": "warning",
  "content": {"down_mbps": 120.4, "up_mbps": 48.0},
  "source": "udm-wan-speed-monitor"
}
```

Antwort `StatusOut`: `{"status": "ok"}`

Verarbeitung: Ereignis `bridge_alert` (Quelle `bridge`, Bereich Internet-Kontext),
Stufe aus `level` (`critical|crit|error|alarm|alert|fatal|down` → critical,
`warning|warn` → warning, sonst info). Gleiche Meldung (WAN + Titel) höchstens
einmal je 60 s. Nennt die Meldung eindeutig einen Ausfall bzw. dessen Ende
(`content.up`/`wan_up`/`online` als bool oder 0/1, sonst Stichwörter wie
„ausgefallen“, „offline“, „down“ bzw. „wieder online“, „restored“), schreibt der
Server zusätzlich `wan_context` mit `source="webhook"` und `up`.

#### `GET /api/v2/home-health`

Ampel „Heimnetz“ für den Speed-Monitor. Offen (kein Token, nur lesend), damit
der Speed-Monitor sie ohne Einrichtung abfragen kann; Abfrage alle 30–60 s genügt.

Zählt **nur drinnen**: offene Störungsfälle (außer `scope.area == "internet"`;
Stufe aus `scope.level`, sonst warning), Ereignisse der letzten 15 min mit
warning/critical (ohne Bereich `internet`, ohne Quelle `bridge`, ohne den
Internet-Dauerping, Überwachungs-Schalter beachtet), Gateway-CPU/-Speicher/-Temperatur,
UniFi-Geräte offline. So meldet der Speed-Monitor seine eigene WAN-Störung nicht
als „Heimnetz rot“ zurück. `level` = `unknown`, solange keine Daten aus dem
Heimnetz vorliegen. `reasons` höchstens 6, `incidents` höchstens 5 (neueste zuerst),
`open_incidents` ist die Gesamtzahl.

```json
{
  "level": "warning",
  "label": "Heimnetz",
  "text": "WLAN 1.OG ausgelastet",
  "reasons": ["AP 1.OG: Kanalauslastung 88 %", "PC-Wohnzimmer: Paketverlust"],
  "open_incidents": 1,
  "incidents": [{"id": 31, "title": "WLAN 1.OG ausgelastet", "opened_ts": 1766499500.0}],
  "ts": 1766500100.0,
  "version": "v2.0.0-dev"
}
```

#### `GET /api/v2/bridge/status` (Ergänzung P4)

Zustand der Brücke für Einstellungen und Übersicht (offen, enthält kein Token):

```json
{
  "enabled": true, "prom_configured": true, "webhook_token_set": true,
  "prometheus": {"last_ok_ts": 1766500090.0, "last_attempt_ts": 1766500090.0,
                 "last_error": null, "consecutive_failures": 0, "wan": "WAN1"},
  "wan_context": {"ts": 1766500090.0, "source": "speed_monitor", "up": true,
                  "latency_ms": 12.5, "down_bps": 950000000.0, "up_bps": 48000000.0,
                  "loss_percent": 0.0, "jitter_ms": 1.3, "up_source": "speed_monitor", "age_s": 10.0},
  "ts": 1766500100.0
}
```

`wan_context` ist der beste verfügbare Internet-Kontext (`nc.bridge.context.current()`):
Speed-Monitor, wenn jünger als 3 Abruf-Intervalle (mind. 120 s), sonst die
Gateway-Grundabfrage (`unifi_gateway`, jünger als 10 min), sonst `null`. Ein
neuerer Webhook-Eintrag überschreibt nur `up` (`up_source = "webhook"`).

#### `POST /api/v2/bridge/test` (Ergänzung P4, Admin)

Body `{"url": "http://192.168.1.20:9877/metrics"}` (leer = gespeicherte Adresse).
Speichert nichts. Antwort `{"ok": true, "message": "...", "wan": "WAN1",
"values": {up, latency_ms, down_bps, up_bps, loss_percent, jitter_ms}}` bzw.
`{"ok": false, "message": "Nicht erreichbar (ConnectError)"}`.

### 5.8 Benachrichtigungen (P5)

Alle Endpunkte nur für Admins (`require_admin`).

- **`GET /api/v2/notify/status`** – `channels` (je Kanal `channel`, `label`,
  `configured`, `last_sent_ts`, `last_error`, `last_error_ts`), `min_severity`,
  `bundle_minutes`, `quiet_hours` (`start`, `end`, `valid`, `active_now`,
  `critical_passes` = `notify_quiet_critical`), `dashboard_url` (Link-Basis oder
  `null`), `dispatcher` (`pending`, `quiet_now`, `last_flush_ts`,
  `open_incidents_notified`), `mqtt` (`last_ok_ts`, `last_error`, `discovery_sent`), `ts`.
- **`GET /api/v2/notify/log?limit=&channel=`** – Versandprotokoll (`notify_log`),
  neueste zuerst, `limit` 1–1000 (Standard 100); `status`: `sent` | `failed` | `suppressed`.
- **`POST /api/v2/notify/test`** – `{"channel": "ntfy" | "telegram" | "gotify" | "webhook" | "mail" | "mqtt", …ungespeicherte Einstellungen}`.
  Der Ein-Schalter muss nicht gespeichert sein. Ändert der Body die Zieladresse eines
  Kanals, wird das gespeicherte Geheimnis nicht mitgeschickt. Antwort `ResultOut`.
- **`POST /api/v2/notify/mqtt/publish`** – Zustand und Home-Assistant-Discovery sofort
  an den Broker (Body wie beim Test, ohne `channel`). Antwort `ResultOut`.

Verhalten des Versands (Einstellungen der Gruppe `notify`):

- `notify_quiet_critical` (Standard `true`): In der Ruhezeit gehen **kritische**
  Meldungen (kritische Ereignisse, kritische Störungsfälle) sofort raus, mit dem Hinweis
  „trotz Ruhezeit“; alles andere kommt nach der Ruhezeit als Zusammenfassung. `false` =
  die Ruhezeit hält alles zurück.
- `notify_dashboard_url` (z. B. `http://192.168.1.10:8000`, leer = kein Link; nur
  `http(s)://`): Jede Nachricht endet mit `Dashboard: <url>/` bzw. bei einem Störungsfall
  `<url>/#/incidents/<id>`. ntfy bekommt den Link als `click`, Gotify als
  `extras.client::notification.click.url`, der Webhook (und MQTT `…/notification`) als Feld `url`.
- `mqtt_interval_seconds` (Standard 60, 10–3600): Takt, in dem der Zustand an
  `<prefix>/state` geht.

### 5.9 Messung an diesem PC (P12)

Der Server misst den PC, auf dem er läuft, selbst mit, mit demselben Messkern wie der
Agent (`ncommon.measure`, siehe `docs/mess-bibliothek.md`): Ping/Jitter/Verlust zu
Gateway (`ping_target_local`), optional Etagen-Switch (`local_floor_switch`) und
Internet (`ping_target_internet`, optional `local_internet_extra`), WLAN-Telemetrie und
bei Auffälligkeiten Traceroute. Das gilt in Stufe 1 (lokal) und Stufe 2 (Server-Modul).
Die Werte landen wie ein Agent-Report unter `local_device_name` (leer = Computername)
in `measurements`, `clients`, `events` und `traceroutes`; Aufträge an diesen
Gerätenamen (Marker, `measure_now`, Traceroute von Hand) arbeitet der Messkern direkt
ab. Ein- und ausschalten: `local_measure_enabled` (Standard an). Schwellen aus der Gruppe
„Agenten“ (`loss_percent_warn`, `jitter_ms_warn`, `traceroute_auto`).

#### `GET /api/v2/local/status`

```json
{
  "enabled": true, "running": true,
  "device_id": "nc1-3f9c0d2a7b1e4c5d6e7f8a9b", "device_name": "BUERO-PC", "floor": "EG",
  "interval_seconds": 10,
  "targets": [{"label": "Gateway", "target": "192.168.1.1"}, {"label": "Internet-1", "target": "1.1.1.1"}],
  "last_cycle_ts": 1766800000.0, "connection_type": "WLAN",
  "wlan": {"ssid": "Heimnetz", "bssid": "aa:bb:cc:dd:ee:01", "rssi_dbm": -61, "band": "5", "...": "..."},
  "wlan_problem": null,
  "measurements": [{"label": "Gateway", "ip": "192.168.1.1", "loss_percent": 0.0,
                    "avg_latency_ms": 2.1, "jitter_ms": 0.4, "level": "ok"}],
  "events_last_cycle": 0, "traces_running": 0,
  "last_traceroute": null, "last_command": null,
  "log": ["[02:41:10] Messung an diesem PC gestartet: 'BUERO-PC', Ziele Gateway, Internet-1"]
}
```

`wlan_problem`: `location_permission` (Windows 11 24H2 ohne Ortungsfreigabe für
Desktop-Apps) oder `no_adapter`. `log`: die letzten 50 Protokollzeilen.

---

### 5.10 Kopplung von Agenten (P13, Konzept 2.1 Regel 3)

Modelle in `server/nc/api/pairing.py`, Logik in `server/nc/core/pairing.py`,
mDNS in `server/nc/collectors/mdns.py`, Agent-Seite in `agent/pairing.py`.
Nur mit eingeschaltetem Server-Modul; sonst **409** `server_module_required`.

**Ablauf**

1. Am Server: `POST /api/v2/admin/pairing/code` erzeugt einen **6-stelligen Code**.
   Er gilt **10 Minuten** für **genau eine** Kopplung und liegt nur im Speicher. Ein neuer
   Code ersetzt den alten.
2. Der Agent findet den Server per **mDNS** (`_nmcatcher._tcp.local.`, TXT
   `app=NightmareCatcher`, `version`, `pairing_api=1`, `name`, `path=/`) oder über die
   eingegebene Adresse (Standard-Port 8000) und prüft sie mit `GET /api/v2/pairing/info`.
3. `POST /api/v2/pairing/claim` mit Code, Gerätename und Geräte-ID (P12) liefert das
   **eigene Agent-Token** (einmalig im Klartext) und die Vorgaben.
4. Der Agent schickt das Token wie bisher als `X-Agent-Token`. Der Server speichert nur
   den SHA-256-Hash (Einstellungs-Tabelle, Schlüssel `paired_agents`, kein Teil von
   Export/Import).
5. Ein gekoppelter Agent **wertet nicht nach eigenen Regeln aus**: Takt, Pings, Gateway,
   Internet-Ziele und Schwellen holt er alle 5 Minuten über `GET /api/v2/agent/config`.
   Lokal bleiben Gerätename, Etage und Etagen-Switch.

**Regeln**

- Ab dem ersten gekoppelten Agenten ist der Empfang nicht mehr offen (siehe Agent-Token).
- Koppelt ein PC mit derselben Geräte-ID erneut, ersetzt der neue Eintrag den alten
  (altes Token ungültig). Entfernen am Server macht das Token sofort ungültig.
- Raten: je Client-Adresse 5 Fehlversuche in 5 Minuten (danach **429**), insgesamt
  5 falsche Codes je erzeugtem Code (danach ist der Code verbraucht, **410**
  `pairing_exhausted`).

#### `POST /api/v2/pairing/claim`

```json
{"code": "482913", "device_name": "NOTEBOOK-OG", "device_id": "nc1-0123456789abcdef01234567",
 "floor": "1.OG", "agent_version": "2.1.0"}
```

Antwort **200**:

```json
{"agent_id": "a1b2c3d4e5f60708", "agent_token": "<43 Zeichen>", "server_name": "SERVER-PC",
 "version": "2.1.0",
 "config": {"report_interval_seconds": 10, "ping_count": 8, "gateway": "192.168.1.1",
            "internet": ["1.1.1.1"], "loss_percent_trigger": 1.0, "jitter_ms_trigger": 10.0,
            "traceroute_on_anomaly": true}}
```

Fehler: **401** `pairing_invalid` (Code falsch), **410** `pairing_expired` |
`pairing_none` (kein Code offen) | `pairing_exhausted`, **429** Ratenbremse;
`detail` = `{"code": …, "message": …}`.

#### `GET /api/v2/pairing/info`

`{"app": "NightmareCatcher", "version": "2.1.0", "server_name": "SERVER-PC", "pairing_api": 1, "pairing_open": true}`

#### `GET /api/v2/agent/config` (Agent-Token)

Wie `config` oben. Quellen: `agent_report_interval_seconds`, `agent_ping_count`,
`ping_target_local`, `ping_target_internet` (+ `local_internet_extra`),
`loss_percent_warn`, `jitter_ms_warn`, `traceroute_auto`.

#### `GET /api/v2/admin/pairing`

```json
{"server_name": "SERVER-PC", "stage": "server",
 "pairing": {"code": "482913", "expires_at": 1766800600.0, "ttl_seconds": 540},
 "agents": [{"id": "a1b2c3d4e5f60708", "device_name": "NOTEBOOK-OG", "device_id": "nc1-…",
             "floor": "1.OG", "paired_at": 1766800000.0, "last_seen": 1766800300.0,
             "agent_version": "2.1.0"}],
 "urls": ["http://192.168.1.78:8000"],
 "mdns": {"enabled": true, "active": true, "available": true, "detail": "…"},
 "shared_token_set": false, "open_without_token": false}
```

`pairing.code` ist `null`, wenn kein Code offen ist. `last_seen` wird höchstens
einmal je Minute in die Datenbank geschrieben.

Einstellungen (Gruppe „Agenten“): `agent_mdns_enabled` (Standard an),
`agent_report_interval_seconds` (10), `agent_ping_count` (8).

### 5.9 Ausbaustufe (P11, `GET /api/v2/meta/capabilities`)

```json
{
  "stage": "local",                       // "local" (Stufe 1) | "server" (Stufe 2)
  "server_module_enabled": false,
  "bind": {"host": "127.0.0.1", "port": 8000, "lan": false},   // null, wenn nicht über run.py gestartet
  "restart_required": false,              // Bindung passt (noch) nicht zur Stufe; run.py bindet gleich neu
  "access": {"session_required": true, "session": true,
             "admin_password_relevant": false, "admin_password_set": false},
  "features": {
    "agents":   {"label": "Weitere Agenten und Befehlskanal", "status": "unavailable",
                 "hint": "Nur mit Server-Modul möglich", "detail": "…", "requires_server_module": true},
    "diagnosis": {"label": "Diagnose", "status": "limited",
                  "hint": "Volle Funktion mit Server-Modul", "detail": "Lokal: dieser PC und UniFi. …",
                  "requires_server_module": false},
    "settings": {"label": "Einstellungen", "status": "full", "hint": null, "detail": null,
                 "requires_server_module": false}
  }
}
```

Funktionen (feste IDs, Reihenfolge = Anzeige): `agents`, `remote_access`,
`reports_24_7` (Stufe 1: `unavailable`); `diagnosis`, `device_watch`, `gauges`,
`patterns`, `notifications` (Stufe 1: `limited`); `local_measurement`,
`unifi_detectors`, `speed_monitor_bridge`, `settings` (immer `full`). In Stufe 2
ist alles `full`, `hint`/`detail` sind dann `null`. Neue Funktionen nur in
`core/capabilities.py` (`FEATURES`) ergänzen.

Python-Seite für andere Pakete: `capabilities.stage()`, `status(id)`,
`is_available(id)`, `require(id)` (FastAPI-Abhängigkeit, 409
`server_module_required`), `snapshot()`.

### 5.10 Einrichtungsassistent und eigenes Fenster (P15)

`GET /api/v2/meta/capabilities` (5.9) enthält zusätzlich:

```json
{
  "features": {"agents": {"…": "…", "local_status": "unavailable"}},   // Status in Stufe 1, auch wenn Stufe 2 läuft
  "setup": {"completed": false, "choice": null, "ts": null},          // choice: "local" | "server" | "skipped"
  "ui": {"open_mode": "window", "desktop": true, "window_supported": true}
}
```

- `setup.completed: false` → die Oberfläche zeigt den Assistenten (nur am PC selbst mit
  Sitzung, `access.session`). Ohne gespeicherten Zustand gilt die Einrichtung als erledigt,
  wenn das Server-Modul an ist (Bestands-DBs) oder eine UniFi-Adresse eingetragen ist.
  Der Zustand (Schlüssel `ui_setup`) ist gerätebezogen: weder Export noch Import.
- `POST /api/v2/meta/setup` `{"completed": true, "choice": "local"}` speichert; `{"completed": false}`
  zeigt den Assistenten beim nächsten Öffnen wieder. Ungültige `choice` → 422.
  Die Stufe selbst schaltet der Assistent über `PUT /api/v2/admin/settings`
  (`server_module_enabled`, als letzten Schritt, weil der Server danach neu bindet).
- `ui.open_mode` = Einstellung `ui_open_mode` (`window` | `browser`, Gruppe Allgemein).
  `ui.desktop`: ein Desktop-Startadapter (Tray) läuft in diesem Prozess. `ui.window_supported`:
  pywebview ist installiert (ob WebView2 vorhanden ist, zeigt erst das Fenster).
- Start des Fensters und Protokoll: [desktop-fenster.md](desktop-fenster.md).

### 5.12 Rollenwechsel (P14, Konzept 2.1 Regel 1 und 2)

Ablauf und Regeln: [rollenwechsel.md](rollenwechsel.md). Kurz: Wird ein anderer PC
Heimnetz-Server, wechselt der bisher lokale PC mit `POST /api/v2/role/agent` zur
Rolle `agent`, lädt seine Historie einmalig hoch und fragt UniFi nicht mehr ab.

`GET /api/v2/role` (am PC selbst; das Agent-Token wird nie zurückgegeben):

```json
{
  "role": "agent",                         // "standalone" | "agent"
  "stage": "local", "server_module_enabled": false,
  "unifi_poller": false,                   // Regel 1: fragt diese Instanz UniFi ab?
  "upstream": {"url": "http://192.168.1.10:8000", "name": null, "token_set": true},
  "last_upstream": null,                   // nach Rückkehr zu standalone: der frühere Server
  "switched_ts": 1766800000.0,
  "upload": {"state": "done",              // none | pending | running | done | failed
             "error": null, "attempts": 1, "finished_ts": 1766800042.0,
             "progress": {"measurements": {"total": 1200, "sent": 1200, "imported": 1198,
                                           "skipped": 2, "remaining": 0}}},
  "paused_loops": ["bridge_prometheus", "diagnosis", "local_measure", "mail_report",
                   "notify_dispatch", "notify_mqtt", "server_ping", "unifi_poll"]
}
```

`POST /api/v2/role/agent` `{"server_url": "192.168.1.10:8000", "agent_token": "…",
"server_name": null}`: Adresse ohne Schema wird `http://…`; Pfad, Parameter und
Zugangsdaten in der Adresse werden abgelehnt (409 `role_change_refused`), ebenso der
Wechsel, solange hier das Server-Modul an ist. `POST /api/v2/role/check` mit
demselben Körper prüft nur (Server erreichbar, Stufe 2, Token passt) und antwortet
`{"ok", "reachable", "server_module", "token_ok", "version", "message"}`.

Kopplungscode statt Token (2.1, P17): `{"server_url": "…", "pairing_code": "123456"}`
(ohne `agent_token`). `check` fragt dann nur `GET /api/v2/pairing/info` am Ziel
(Server-Modul an, Kopplung offen) und löst den Code **nicht** ein. `agent` prüft
genauso, löst den Code dann wie ein Agent ein (`POST /api/v2/pairing/claim` mit fester
Geräte-ID und Gerätename) und wechselt mit dem erhaltenen eigenen Token. Ist hier das
Server-Modul an, wird abgelehnt, bevor der Code verbraucht wird.

Server-Seite (`require_agent`, nur Stufe 2), Quelle = feste Geräte-ID (`nc1-…`):

```
GET  /api/v2/migration/history?source=nc1-…
  -> {"source_id", "source_name", "started_ts", "finished_ts",
      "tables": {"measurements": {"last_rowid": 1200, "imported": 1198, "skipped": 2}}}
POST /api/v2/migration/history/batch
  {"source": "nc1-…", "source_name": "Buero", "table": "measurements",
   "rows": [{"_rowid": 1, "ts": …, "device_name": "Buero", …}]}      // höchstens 500 Zeilen
  -> {"imported": 1, "skipped": 0, "last_rowid": 1}
POST /api/v2/migration/history/finish  {"source": "nc1-…", "source_name": "Buero"}
```

Zeilen mit `_rowid` bis zur übernommenen Marke werden übersprungen (Wiederholungen
sind harmlos). Tabellen und Übernahmeart: `nc/migration/tables.py`. Unbekannte
Tabelle oder Quelle mit unerlaubten Zeichen: 422.

## 6. Modell-Index (`server/nc/api/models.py`)

| Bereich | Modelle |
|---|---|
| Allgemein | `NotImplementedOut`, `StatusOut`, `ResultOut`, `EventOut`, `EventWithRelatedOut` |
| Admin | `UnifiTestPart`, `UnifiTestOut` |
| Ingest | `MeasurementIn`, `EventIn`, `ReportIn`, `ReportOut`, `AgentCommand`, `AgentCommandsOut`, `AgentCommandCreateIn`, `AgentCommandCreateOut`, `AgentCommandResultIn`, `TracerouteHop`, `TracerouteIn`, `TracerouteOut`, `TracerouteCreatedOut` |
| Messung an diesem PC (P12) | `LocalTarget`, `LocalStatusOut` |
| Übersicht/Störungen (P3) | `Evidence`, `Diagnosis`, `AreaHealth`, `IncidentSummary`, `FloorTile`, `OverviewOut`, `IncidentListOut`, `IncidentDetailOut`, `MarkIn`, `MarkOut` |
| Geräte (P7) | `ClientSummary`, `ClientListOut`, `ClientSample`, `RoamEntry`, `LatencyBucket`, `LatencyDistributionOut`, `ClientDetailOut` |
| Netz (P7) | `UnifiDeviceOut`, `TopologyNode`, `TopologyOut` |
| Interner Durchsatz (P2) | `LanThroughputPoint`, `LanThroughputItem`, `LanThroughputOut` |
| Muster (P3) | `HeatmapOut`, `PatternItem`, `PatternsOut` |
| Brücke (P4) | `BridgeWebhookIn`, `HomeHealthIncident`, `HomeHealthOut` |
| Meta/Basis | `CategoryMeta`, `CategoriesOut`, `VersionOut`, `HealthSummaryOut`, `LoopStatus`, `AdminStatusOut`, `SettingsErrorOut` |

Typen: `Level = ok|warning|critical|unknown`, `Severity = info|warning|critical`,
`Range = 5m|1h|24h|7d|30d`.
