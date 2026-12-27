# Changelog

## v2.1.0 (unveröffentlicht, Entwurf)

Ein Programm, drei Ausbaustufen: nur dieser PC (ab Werk), Heimnetz-Server per
Schalter, Agenten per Code. Update von 2.0: [docs/migration-2.0-nach-2.1.md](docs/migration-2.0-nach-2.1.md).

### Neu
- **Server-Modul als Schalter** (Einstellungen → Server-Modul, ab Werk aus): Ohne
  Server-Modul läuft NightmareCatcher nur an diesem PC (Bindung 127.0.0.1, keine
  Agenten, kein Zugriff vom Handy). Eingeschaltet wird der PC zum Heimnetz-Server;
  das Umschalten bindet ohne Neustart neu. Bestehende Installationen bleiben Server.
- `GET /api/v2/meta/capabilities`: Stufe und Funktionsumfang für die Oberfläche
  („Volle Funktion mit Server-Modul“ statt gesperrter Knöpfe).
- **Rollenwechsel ohne Datenverlust** (Einstellungen → Server-Modul → Rollenwechsel):
  Wird ein anderer PC Heimnetz-Server, lädt der bisherige PC seine Historie einmalig
  dorthin hoch (wiederaufnehmbar, ohne Doppelte) und meldet danach als Agent: Seine
  Messung läuft weiter und geht an den Server. Eigene UniFi-Abfrage, Diagnose und
  Benachrichtigungen ruhen, damit nur der Server UniFi abfragt. Die Daten bleiben zusätzlich auf dem alten PC.
  Details: [docs/rollenwechsel.md](docs/rollenwechsel.md).
- **Dauerdienst** (P16): Dieselbe EXE läuft als Windows-Dienst und misst nach einem
  Neustart auch ohne Anmeldung. Einrichten über das Tray-Menü („Als Dauerdienst
  einrichten …“) oder `NightmareCatcher-Server.exe service install`. Daten ziehen nach
  `%ProgramData%\NightmareCatcher` um, eigenes Dienstkonto, automatischer Wiederanlauf.
  Danach ist das Desktop-Programm nur noch Tray-Symbol für den Dienst. Siehe
  [docs/dienst.md](docs/dienst.md).
- **Einrichtungsassistent** beim ersten Start: Betriebsart wählen (Nur dieser PC oder
  Heimnetz-Server), UniFi-Zugang (optional, mit Verbindungstest), Admin-Passwort für den
  Server, Fenster oder Browser. Jederzeit erneut über das Menü oder Einstellungen →
  Server-Modul. Bestehende Installationen sehen ihn nicht.
- **Hinweise statt Sperren**: Seiten mit eingeschränkter Funktion (Diagnose, Geräte-Wächter,
  Tachos, Muster) zeigen oben „Volle Funktion mit Server-Modul“ (ausblendbar), die
  Einstellungen einen Überblick je Funktion und Hinweise an den betroffenen Karten. Die
  Statusleiste zeigt die Betriebsart.
- **Eigenes Fenster**: Die Oberfläche öffnet sich ab Werk in einem eigenen Fenster
  (WebView2 über pywebview, zweiter Prozess derselben EXE). Fehlt die WebView2-Laufzeit,
  öffnet sich der Browser. Umstellbar unter Einstellungen → Allgemein; im Fenster bietet
  das Menü „Im Browser öffnen“.
- **Agenten per Code koppeln**: Der Server zeigt unter Einstellungen → Server-Modul
  einen 6-stelligen Code; der Agent findet den Server per mDNS (oder über die
  Adresse) und bekommt beim Koppeln sein eigenes Agent-Token. Gekoppelte Agenten
  lassen sich am Server einzeln entfernen.
- **Rollenwechsel per Kopplungscode**: Der bisherige PC findet den neuen Server per
  mDNS („Server im Heimnetz suchen“) und übergibt mit dessen 6-stelligem Code, ohne
  ein Agent-Token abzutippen. Der Code wird erst beim Übergeben eingelöst.
- **Hinweis „Heimnetz-Server gefunden“** (Konzept Regel 1): Ohne Server-Modul sucht
  das Programm alle 5 Minuten per mDNS nach einem Server im Heimnetz. Findet es einen,
  zeigt die Oberfläche oben einen ausblendbaren Hinweis mit „Anschließen …“, der zum
  vorausgefüllten Rollenwechsel führt. Umgeschaltet wird nur nach Bestätigung.
- **Schlanker Agent**: Gekoppelt übernimmt der Agent Messtakt, Ziele und Schwellen
  vom Server; in seinen Einstellungen bleiben Gerätename, Etage und Etagen-Switch.

### Sicherheit
- **Lokales Sitzungs-Token**: Die Oberfläche öffnet sich über ein einmaliges
  Start-Token und bekommt ein Sitzungs-Cookie. Andere Programme am PC und fremde
  Webseiten im Browser erreichen die API ohne dieses Token nicht mehr (Stufe 1)
  bzw. bekommen keine Admin-Rechte mehr (Stufe 2).
- Schreibende Anfragen mit Sitzungs-Cookie brauchen eine passende Herkunftsangabe.
- Tray und eigenes Fenster holen sich ihre Sitzung beim Dienst über einen Schlüssel im
  geschützten Datenordner (`POST /session/launch`), nie über die Kommandozeile.
- Ab dem ersten gekoppelten Agenten nimmt der Server nur noch Agenten mit gültigem
  Token an (vorher offen, solange kein gemeinsames Token gesetzt war).
- **Sicherung ohne Zugangsdaten** als Standard; Passwörter und Tokens nur nach
  ausdrücklicher Bestätigung (Häkchen, `POST …/settings/export` mit `confirm`).

### Behoben
- Rollenwechsel: „Verbindung prüfen“ zeigt die Version des Servers wieder an (las ein
  falsches Feld).
- Kopplung gegen einen PC ohne Server-Modul: verständliche Meldung statt „HTTP 401“.
- Übersicht in Stufe 1 ohne Messwerte fragt nicht mehr nach einem Agenten.

### Geändert
- Version 2.1.0.
- Die mDNS-Suche liegt jetzt im gemeinsamen Paket (`ncommon.discovery`) für Agent und
  Rollenwechsel.
- Das Desktop-Programm legt seine Daten im Ordner der EXE ab statt im aktuellen
  Verzeichnis (beim Autostart war das oft `C:\Windows\System32`).

## v2.0.0 (unveröffentlicht, Entwurf)

NightmareCatcher 2.0 ist ein Neubau mit geschärftem Profil: **Ursachensuche im
Heimnetz**. Die Internetleitung gehört dem udm-wan-speed-monitor, beide Apps
tauschen Daten aus. Update-Hinweise: [docs/migration-1.4-nach-2.0.md](docs/migration-1.4-nach-2.0.md).

### Neu
- **Diagnose in einem Satz** auf der Übersicht, mit Konfidenz und Belegen.
- **Störungsfälle**: zusammengehörende Ereignisse werden gruppiert, mit
  Schweregrad, Zeitachse, betroffenen Geräten und Traceroutes.
- **Marker „Jetzt ruckelt es“** mit Analyse-Schnappschuss; der Server lässt die
  Agenten dabei sofort eine Traceroute messen.
- **Agent 2.0**: WLAN-Werte je Messung (Signal, Kanal, Band, BSSID,
  Übertragungsrate), Traceroute bei Auffälligkeit und auf Befehl, Befehlskanal
  vom Server, eigenes Statusfenster in der neuen Optik, optionales Agent-Token.
- **UniFi-Hybrid**: Nur-Lese-Konto als Hauptquelle, API-Key (Integration API) als
  Rückfall. Clients mit Anschluss (AP/Port), Netzplan, Erkennung neuer Geräte,
  Roaming mit AP-Namen, eigene Meldung „Link-Geschwindigkeit gefallen“.
- **Tachos für den internen Verkehr** (Uplinks und Ports von Switches und APs)
  mit Warnung ab 70 % und kritisch ab 90 %; Netzplan färbt Verbindungen nach
  Auslastung.
- **Neue Oberfläche** mit den Seiten Übersicht, Störungen, Geräte (Latenz-
  Verteilung p50/p95/p99), Netz, Muster (Heatmap, Wiederkehr-Muster) und
  Einstellungen; Optik wie der Speed-Monitor, drei Farbschemata, handytauglich.
- **Speed-Monitor-Brücke**: liest dessen Prometheus-Werte, empfängt seinen
  Webhook, liefert ihm die Ampel `GET /api/v2/home-health` (nur Heimnetz).
- **Benachrichtigungen**: ntfy, Telegram, Gotify, Webhook, Mail, MQTT mit
  Home-Assistant-Discovery; Ruhezeit (Kritisches darf durch), Bündelung, Link
  zur Störung.
- **Eigene Kategorien** für den Internet-Ping (färbt jetzt den Bereich Internet
  statt LAN) und für sinkende Link-Geschwindigkeit.
- **Windows-Build in der CI**, Release-Workflow legt nur Entwurfs-Releases an,
  neues App-Icon (Tray, Fenster, Web).
- Geheimnisse (z. B. Agent-Token, API-Key) lassen sich in den Einstellungen
  wieder entfernen; der UniFi-Test prüft Login und API-Key getrennt.
- Sicherheit: Schutz gegen DNS-Rebinding und fremde Webseiten (Host- und
  Origin-Prüfung, Clickjacking-Schutz), Größenlimits, Rate-Limit auch für das
  Agent-Token, Zertifikatsprüfung beim Mailversand, Agent-Aufträge nur als Admin.
- Die Datenbank wird vor einer Migration automatisch gesichert
  (`netdiag.db.v0-backup` beim Update von 1.x).
- API v2 unter `/api/v2/…`, beschrieben in `docs/api-v2.md`.

### Entfernt
- Speedtest-Automatik, Speedmeter (WAN-Tachos) und Speedtest-Verlauf. Das macht
  der Speed-Monitor. Alte Speedtest-Daten bleiben in der Datenbank, bis die
  Aufbewahrung sie löscht.
- Alte Übersicht (`legacy.html`) und alte Einstellungen-Seite; `/settings` leitet
  auf die neue Seite weiter.
- v1-Lesepfade der alten Übersicht (`/api/status`, `/api/events`, `/api/heatmap`,
  `/api/history`, `/api/server-pings`, `/api/gateway/health`, `/api/unifi/devices`,
  `/api/floors`, `/api/speedtest`, `/api/unifi/throughput`) und die v1-Admin-Pfade
  (`/api/settings…`, `/api/admin/…`, `/api/autostart`, `/api/unifi/floor-map`).

### Bleibt kompatibel
- v1.4-Agenten melden weiter über `/api/report` und `/api/ping`.
- `/api/mark`, `/api/version` und `/api/health-summary` bleiben.

## v1.4.0 (12.12.2026)
- Zugangsschutz mit Admin-Passwort, Agent-Zwischenspeicher bei Serverausfall,
  parallele Messung ohne Konsolenfenster, schlankere Datenbank (WAL),
  sparsameres Speedmeter.

## v1.3.1
- Review-Funde behoben.

## v1.3.0
- Geräte-Wächter, WLAN-Roaming-Erkennung, Störungs-Heatmap, Speedtest-Automatik,
  Update-Hinweis, Sicherung der Einstellungen.

## v1.2.x
- Verlaufs-Diagramme, Marker-Knopf, Sofort-Alarm, Autostart, Filter, Tests;
  Schutz vor Rate-Limits des Controllers.
