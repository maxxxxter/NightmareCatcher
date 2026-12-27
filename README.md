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

## Ein Programm, drei Ausbaustufen (ab 2.1)

| Stufe | Für wen | Was läuft |
|---|---|---|
| **1 Nur dieser PC** (ab Werk) | ein PC | Oberfläche im eigenen Fenster, eigene Messung (Ping, WLAN, Traceroute), UniFi direkt, Benachrichtigungen solange das Programm läuft. Nur über 127.0.0.1 erreichbar, keine Firewall-Freigabe, kein Passwort nötig. |
| **2 Heimnetz-Server** (Schalter) | ein PC, der immer läuft | derselbe Kern, im Heimnetz erreichbar (Handy, andere Browser), nimmt Agenten an, Berichte und Alarme rund um die Uhr, optional als Windows-Dienst. Fragt als einziger UniFi ab. |
| **3 Agenten** | weitere PCs | schlanker Messdienst mit Tray-Symbol, per 6-stelligem Code mit dem Server gekoppelt. |

Beim ersten Start fragt ein **Einrichtungsassistent** nach der Stufe. Umschalten
geht jederzeit unter Einstellungen → Server-Modul, ohne Neustart und ohne
Datenverlust. Wird später ein anderer PC Heimnetz-Server, übergibt der bisherige
PC dort per Kopplungscode seine Historie und misst als Agent weiter
([docs/rollenwechsel.md](docs/rollenwechsel.md)).

Ohne Server-Modul gesperrt ist nur, was technisch einen Server braucht: weitere
Agenten, Zugriff von anderen Geräten, Berichte rund um die Uhr. Diagnose,
Geräte-Wächter, Tachos und Muster laufen auch lokal, mit dem Hinweis „Volle
Funktion mit Server-Modul“ (z. B. fehlt der Etagenvergleich, und wenn der PC aus
ist, entstehen Lücken).

## Was NightmareCatcher kann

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

Stufe 1 (ein PC): Kern, Messung und Oberfläche laufen in einem Programm auf
127.0.0.1. Stufe 2 (Heimnetz-Server):

```
PC/Notebook (Agent) ──┐
PC/Notebook (Agent) ──┼──► Server (FastAPI + SQLite) ──► Oberfläche im Browser
PC/Notebook (Agent) ──┘          │   │   │
                                 │   │   └──► Benachrichtigungen (ntfy, Telegram, Gotify, Webhook, Mail, MQTT)
                                 │   └──────► udm-wan-speed-monitor (Prometheus lesen, Webhook empfangen, home-health liefern)
                                 └──────────► UniFi-Controller (Nur-Lese-Konto, API-Key als Rückfall)
```

Der Server misst auch selbst (wie in Stufe 1). Agenten sind Sensoren ohne eigene
Auswertung: Takt, Ziele und Schwellen bekommen sie beim Koppeln vom Server.

Technische Details: [docs/architektur.md](docs/architektur.md),
API: [docs/api-v2.md](docs/api-v2.md), Agent: [agent/README.md](agent/README.md).

## Schnellstart mit den EXE-Dateien

Fertige Programme liegen am GitHub-Release, Python ist dafür nicht nötig.

- **NightmareCatcher:** `NightmareCatcher-Server.exe` doppelklicken. Das Programm
  startet auf Port 8000, öffnet die Oberfläche im eigenen Fenster (fehlt die
  WebView2-Laufzeit, im Browser) und legt ein Tray-Symbol ab. Beim ersten Start
  führt der Assistent durch Stufe, UniFi-Zugang und, für den Heimnetz-Server, das
  Admin-Passwort. Beenden per Rechtsklick auf das Symbol. Start ohne Oberfläche:
  `--no-browser`, ohne Tray: `--no-tray`. Log: `nightmarecatcher-server.log`
  neben der EXE.
- **Agent** (nur mit Heimnetz-Server): am Server unter Einstellungen →
  Server-Modul → Agenten koppeln einen Code erzeugen. Dann
  `NightmareCatcher-Agent.exe` auf dem anderen PC starten, den gefundenen Server
  wählen (oder seine Adresse eingeben) und den Code eintippen. Gerätename und
  Etage bleiben am Agenten einstellbar. Schließen (X) legt den Agent ins Tray, er
  misst weiter.

Beide EXEs legen ihre Daten im Ordner der EXE ab (`netdiag.db` bzw. `agent.db`).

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

Oberfläche: Das Programm öffnet sie selbst (über ein einmaliges Start-Token).
Mit Server-Modul auch von anderen Geräten unter `http://<server-ip>:8000`.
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

- **Stufe 1:** Das Programm ist nur über 127.0.0.1 erreichbar, und auch dort nur
  für die eigene Oberfläche: Sie öffnet sich über ein einmaliges Start-Token und
  bekommt ein Sitzungs-Cookie. Andere Programme am PC und fremde Webseiten im
  Browser erreichen die API ohne dieses Token nicht.
- **Admin-Passwort (Stufe 2):** Einstellungen sind von anderen Geräten nur mit
  Passwort änderbar. Am Server-PC selbst geht es ohne, wenn die Oberfläche über
  das Fenster, das Tray-Symbol oder das Startmenü geöffnet wird (mit
  Sitzungs-Token). Ohne Passwort sind die Einstellungen nur dort änderbar. Die
  Oberfläche selbst bleibt lesbar.
- Läuft auf dem Server-PC eine Weiterleitung (Reverse-Proxy, Portweiterleitung),
  unbedingt ein Admin-Passwort setzen und nur mit `X-Forwarded-For` weiterleiten,
  sonst gelten alle Zugriffe darüber als „am Server-PC“.
- **Agenten:** Jeder gekoppelte Agent hat ein eigenes Token und lässt sich am
  Server einzeln entfernen. Ab dem ersten gekoppelten Agenten nimmt der Server
  nur noch Agenten mit gültigem Token an. Das gemeinsame Agent-Token aus 2.0
  gilt weiter (für ältere Agenten).
- **Sicherung:** Der Export enthält ab Werk keine Passwörter und Tokens; mit
  ausdrücklicher Bestätigung auch diese.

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

## Update

- **Von 2.0 auf 2.1:** [docs/migration-2.0-nach-2.1.md](docs/migration-2.0-nach-2.1.md).
  Kurz: EXE ersetzen und starten. Eine bestehende Installation bleibt
  Heimnetz-Server (Server-Modul an), sieht keinen Assistenten, und gekoppelte wie
  alte Agenten melden weiter.
- **Von 1.4:** [docs/migration-1.4-nach-2.0.md](docs/migration-1.4-nach-2.0.md)
  (gilt genauso für 2.1). Kurz: Server-EXE ersetzen und starten, die Datenbank
  wird automatisch übernommen. Alte Agenten melden weiter.

## Grenzen

- Kein Monitoring des IPTV-Streams selbst und keiner einzelnen Anwendung.
- WLAN-Werte im Agenten nur unter Windows (`netsh`); Windows 11 24H2 kann dafür
  die Ortungsfreigabe verlangen.
- Server-Host und -Port nur in `config.yaml` (Neustart nötig).
- Für den Dauerbetrieb gehört der Heimnetz-Server auf ein Gerät, das immer läuft
  (am besten als Windows-Dienst).
- Stufe 1 misst und meldet nur, solange das Programm läuft.

Änderungen je Version: [CHANGELOG.md](CHANGELOG.md).
