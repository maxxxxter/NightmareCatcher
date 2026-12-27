# NightmareCatcher

**NightmareCatcher findet heraus, warum es im Heimnetz ruckelt:** welches Gerät
leidet, wo im Netz die Ursache liegt (Etage, Switch, Port, Access Point) und ob
das Problem drinnen oder draußen liegt.

Die Startseite beantwortet das in einem Satz, zum Beispiel
„Gerade alles in Ordnung“ oder „Wahrscheinlich: AP 1.OG, Kanal 6 zu 78 %
ausgelastet. Betroffen: Notebook-Marc, TV-Box. Seit 20:14.“ Darunter stehen die
Belege, alles Weitere liegt eine Ebene tiefer.

## Zusammenspiel mit dem udm-wan-speed-monitor

| | NightmareCatcher (drinnen) | udm-wan-speed-monitor (draußen) |
|---|---|---|
| Bereich | PCs mit Agent, Switches, Ports, Access Points, WLAN, Clients, Gateway-CPU/RAM/Temperatur, Controller-Log | Internetleitung: Durchsatz, Speedtest, Bufferbloat, Tarif, Volumen, Ausfälle, öffentliche IP, DNS |
| Tachos | interner Verkehr: Uplinks und Ports von Switches und APs | WAN-Auslastung |
| Austausch | liest die WAN-Werte des Speed-Monitors (Prometheus) und empfängt seine Warnungen (Webhook) | fragt die Ampel „Heimnetz“ ab (`GET /api/v2/home-health`) |

So kann NightmareCatcher sagen „Die Leitung war in Ordnung, der AP im 1.OG war
überlastet“, und der Speed-Monitor kann „Provider“ von „eigenes Netz“
unterscheiden. Speedtest und WAN-Tachos gibt es in NightmareCatcher ab 2.0 nicht
mehr. Ohne Speed-Monitor fragt NightmareCatcher WAN-Status und WAN-Latenz
weiter selbst am Gateway ab, und der eigene Internet-Ping bleibt als Referenz
(„WLAN oder Leitung?“).

## Was NightmareCatcher 2.0 kann

- **Diagnose in einem Satz** mit Konfidenz und Belegen. Ereignisse, die
  zusammengehören, werden zu **Störungsfällen** gruppiert (mit Schweregrad,
  Zeitachse, betroffenen Geräten und Traceroutes).
- **Marker „Jetzt ruckelt es“**: speichert einen Analyse-Schnappschuss und lässt
  die Agenten sofort eine Traceroute messen.
- **Agent 2.0** auf jedem PC: Ping, Jitter und Verlust zu Router, Etagen-Switch
  und Internet, dazu WLAN-Werte je Messung (Signal, Kanal, Band, BSSID,
  Übertragungsrate) und Traceroute bei Auffälligkeiten. Puffert offline und
  liefert nach.
- **UniFi**: Switches, Ports (Fehler, Link-Geschwindigkeit), Access Points
  (Funkqualität, Kanalauslastung), Clients mit Roaming (mit AP-Namen),
  Controller-Log, Gateway-Gesundheit, neue Geräte. Quelle ist ein
  Nur-Lese-Konto, ein API-Key dient als Rückfall.
- **Tachos für den internen Verkehr** je Switch, Port und AP, mit Warnung ab
  70 % und kritisch ab 90 % Auslastung.
- **Seiten**: Übersicht, Störungen, Geräte (Latenz-Verteilung p50/p95/p99,
  Signal, AP-Wechsel), Netz (Netzplan mit Tachos), Muster (Heatmap Wochentag ×
  Stunde, Wiederkehr-Muster), Einstellungen. Drei Farbschemata, auch fürs Handy.
- **Benachrichtigungen**: ntfy, Telegram, Gotify, Webhook, Mail, MQTT mit
  Home-Assistant-Discovery. Ruhezeiten (Kritisches darf durch), Bündelung,
  Link zur Störung.

## Architektur

```
PC/Notebook (Agent) ──┐
PC/Notebook (Agent) ──┼──► Server (FastAPI + SQLite) ──► Oberfläche im Browser
PC/Notebook (Agent) ──┘          │   │   │
                                 │   │   └──► Benachrichtigungen (ntfy, Telegram, Gotify, Webhook, Mail, MQTT)
                                 │   └──────► udm-wan-speed-monitor (Prometheus lesen, Webhook empfangen, home-health liefern)
                                 └──────────► UniFi-Controller (Nur-Lese-Konto, API-Key als Rückfall)
```

Der Server bleibt zentral, weil auf mehreren PCs gemessen wird. Der Agent ist
nur ein Sensor ohne eigene Auswertung.

Technische Details: [docs/architektur.md](docs/architektur.md),
API: [docs/api-v2.md](docs/api-v2.md), Agent: [agent/README.md](agent/README.md).

## Schnellstart mit den EXE-Dateien

Fertige Programme liegen am GitHub-Release, Python ist dafür nicht nötig.

- **Server:** `NightmareCatcher-Server.exe` doppelklicken. Der Server startet auf
  Port 8000, öffnet die Oberfläche im Browser und legt ein Tray-Symbol ab.
  Beenden per Rechtsklick auf das Symbol. Start ohne Browser: `--no-browser`,
  ohne Tray: `--no-tray`. Log: `nightmarecatcher-server.log` neben der EXE.
- **Agent:** `NightmareCatcher-Agent.exe` auf jedem PC doppelklicken, im Fenster
  Server-URL (`http://<server-ip>:8000`), Gerätename und Etage eintragen. Das
  Fenster startet die Messung selbst. Schließen (X) legt den Agent ins Tray, er
  misst weiter.

Beide EXEs legen ihre Daten im Startordner ab (`netdiag.db` bzw. `agent.db`).

**Dauerbetrieb ohne Anmeldung:** Im Tray-Menü des Servers „Als Dauerdienst
einrichten …“ wählen (oder als Administrator `NightmareCatcher-Server.exe service
install`). Dann läuft der Server als Windows-Dienst, startet mit Windows, auch ohne
Anmeldung, und die Daten liegen unter `%ProgramData%\NightmareCatcher`. Details:
[docs/dienst.md](docs/dienst.md).

## Einrichtung aus dem Quellcode

Server (auf einem dauerhaft laufenden PC, Python 3.11 oder neuer):

```powershell
cd server
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

Oberfläche: `http://<server-ip>:8000`, Einstellungen: `http://<server-ip>:8000/#/settings`.
`config.yaml` (Vorlage `config.example.yaml`) ist nur für Host, Port, Datenbankpfad
und die einmalige Erstbefüllung. Alles andere stellst du in der Oberfläche ein.

Agent (auf jedem PC, der mitmessen soll):

```powershell
cd agent
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python agent_gui.py
```

Ohne Fenster: `python agent.py` (nutzt `agent.db`) oder `python agent.py config.yaml`.

## UniFi verbinden

1. **Nur-Lese-Konto (Hauptquelle):** Im UniFi-Network-Controller unter
   *Einstellungen → Admins* einen **lokalen** Benutzer mit Rolle „Nur Lesen“
   anlegen (kein reiner Cloud-SSO-Account). In NightmareCatcher unter
   *Einstellungen → UniFi-Controller* Controller-URL (z. B. `https://192.168.1.1`), Nutzer,
   Passwort und Site eintragen. Bei selbstsigniertem Zertifikat „Zertifikat
   streng prüfen“ ausgeschaltet lassen.
2. **API-Key (Rückfall, empfohlen):** In UniFi Network unter
   *Einstellungen → Integrationen* einen API-Key erzeugen und im Feld
   „API-Key“ eintragen. Er wird genutzt, wenn das Konto ausfällt.
3. Mit **Verbindung testen** prüfen. Login und API-Key werden getrennt geprüft.
4. In der Karte *Etagen der Netzwerkgeräte* (Einstellungen) die erkannten Switches und APs den
   Etagen zuordnen, falls die automatische Zuordnung nicht passt.

## Speed-Monitor koppeln

Unter *Einstellungen → Speed-Monitor*:

- **Prometheus-URL** des Speed-Monitors eintragen (z. B.
  `http://<speed-monitor>:9877/metrics`). Im Speed-Monitor muss dafür „Metriken
  im LAN“ eingeschaltet sein.
- **Webhook-Token** setzen und im Speed-Monitor als Webhook
  `http://<nc-server>:8000/api/v2/bridge/webhook` mit Header
  `X-NC-Token: <token>` eintragen (oder `?token=<token>` an der URL).
- Im Speed-Monitor die Ampel `http://<nc-server>:8000/api/v2/home-health`
  eintragen. Sie zählt nur Störungen im Heimnetz.

## Benachrichtigungen

Unter *Einstellungen → Benachrichtigungen* Kanäle einschalten und mit
**Test senden** prüfen. Mindest-Schweregrad, Bündelung (Minuten) und Ruhezeit
gelten für alle Kanäle. In der Ruhezeit gehen kritische Meldungen standardmäßig
trotzdem raus, alles andere kommt danach gesammelt. Mit „Dashboard-Adresse“ hängt
jede Nachricht einen Link zur Störung an. MQTT veröffentlicht den Zustand für
Home Assistant (Discovery optional).

## Zugangsschutz

- **Admin-Passwort:** Einstellungen sind von anderen Geräten nur mit Passwort
  änderbar. Am Server-PC selbst geht es ohne, wenn die Oberfläche über
  `http://localhost:8000` oder `http://127.0.0.1:8000` geöffnet wird (so öffnet
  sie auch das Tray-Symbol). Ohne Passwort sind die Einstellungen nur dort
  änderbar. Die Oberfläche selbst bleibt lesbar.
- Läuft auf dem Server-PC eine Weiterleitung (Reverse-Proxy, Portweiterleitung),
  unbedingt ein Admin-Passwort setzen und nur mit `X-Forwarded-For` weiterleiten,
  sonst gelten alle Zugriffe darüber als „am Server-PC“.
- **Agent-Token (optional):** Ist es gesetzt, nimmt der Server Messungen nur von
  Agenten mit diesem Token an. Über „Entfernen“ lässt es sich wieder abschalten.

## Vorgehen bei der Fehlersuche

1. Agenten ein bis zwei Tage laufen lassen.
2. Wenn es ruckelt, in der Übersicht auf **Jetzt ruckelt es** drücken.
3. Die Übersicht nennt die wahrscheinliche Ursache, die Seite Störungen zeigt
   die Belege und Traceroutes, die Seite Muster zeigt, ob es immer zur gleichen
   Zeit passiert.
4. Faustregeln: Fehler immer am selben Switch-Port deuten auf Kabel oder
   Hardware, WLAN-Ereignisse auf Funkstörung, Kanalwahl oder Überlastung,
   Verluste überall gleichzeitig auf Gateway oder Leitung (dann im
   Speed-Monitor nachsehen).

## Update von 1.4

Siehe [docs/migration-1.4-nach-2.0.md](docs/migration-1.4-nach-2.0.md). Kurz:
Server-EXE ersetzen und starten, die Datenbank wird automatisch übernommen. Alte
Agenten melden weiter, die neuen bringen WLAN-Werte und Traceroute.

## Grenzen

- Kein Monitoring des IPTV-Streams selbst und keiner einzelnen Anwendung.
- WLAN-Werte im Agenten nur unter Windows (`netsh`); Windows 11 24H2 kann dafür
  die Ortungsfreigabe verlangen.
- Server-Host und -Port nur in `config.yaml` (Neustart nötig).
- Für den Dauerbetrieb gehört der Server auf ein Gerät, das immer läuft.

Änderungen je Version: [CHANGELOG.md](CHANGELOG.md).
