# NightmareCatcher-Agent 2.0

Läuft auf jedem PC im Heimnetz, misst Ping, Jitter und Verlust zu Gateway,
Etagen-Switch und Internet-Zielen und meldet alles an den NightmareCatcher-Server.

## Was der Agent misst und meldet

| Funktion | Wie | Wohin |
|---|---|---|
| Ping/Jitter/Verlust je Ziel | System-`ping`, alle Ziele gleichzeitig | `POST /api/report` |
| WLAN-Telemetrie (F1) | `netsh wlan show interfaces`: SSID, BSSID, Signal %, RSSI dBm, Kanal, Band, Sende-/Empfangsrate, MAC | Felder `rssi_dbm`, `band`, `bssid`, `tx_rate_mbps`, `mac` im Report |
| Traceroute (F2) | `tracert -d` bzw. `traceroute -n`, ausgewertet zu Hops | `POST /api/v2/traceroute` |
| Befehlskanal (F3) | Aufträge kommen in der Antwort auf jeden Report, bei langen Intervallen zusätzlich alle 5 s per `GET /api/v2/agent/commands` | Ergebnis an `/api/v2/agent/commands/{id}/result` bzw. die Traceroute |

Traceroute läuft
- bei einer Auffälligkeit zu einem Internet-Ziel (höchstens einmal je Ziel in 5 Minuten, abschaltbar),
- auf Auftrag des Servers (`kind: "traceroute"`, `payload: {"target": "<Host/IP>", "trigger": "mark|anomaly"}`;
  ohne `target` nimmt der Agent das erste Internet-Ziel),
- über den Knopf **„Es ruckelt gerade!“** im Fenster oder Tray: setzt einen Marker beim Server
  (`POST /api/v2/mark`, Rückfall `/api/mark`). Stößt der Server dabei selbst keine Traceroute an,
  misst der Agent sie direkt (Auslöser `manual`).

Weitere Aufträge: `measure_now` startet sofort einen Messdurchlauf. Unbekannte Aufträge und
ungültige Ziele werden mit `{"ok": false, "error": ...}` beantwortet.

Ist der Server weg, landen Reports **und** Traceroutes im Zwischenspeicher (`agent-outbox.db`)
und werden nachgeliefert, samt Ausfall-Ereignis.

## Mit dem Server koppeln (2.1)

Statt Server-Adresse und Token abzutippen: Am Heimnetz-Server unter Einstellungen →
Server-Modul → „Agenten koppeln“ einen 6-stelligen Code erzeugen, im Agenten
„Mit Server koppeln“ wählen (öffnet sich beim ersten Start von selbst), den gefundenen
Server auswählen (Suche per mDNS) oder die Adresse eingeben und den Code eintragen.

Danach hat der Agent ein eigenes Token und wertet nicht nach eigenen Regeln aus:
Messtakt, Pings, Gateway, Internet-Ziele und Schwellen kommen vom Server und werden
alle 5 Minuten neu geholt. In den Einstellungen bleiben Gerätename, Etage,
Etagen-Switch und Farbschema. Wird der Agent am Server entfernt, zeigt das Fenster
„abgelehnt, bitte neu koppeln“. Ältere Server ohne Kopplung: Adresse und Token wie
bisher von Hand eintragen. Vertrag: `docs/api-v2.md`, Abschnitt 5.10.

## Einstellungen

Im Fenster unter „Einstellungen“, gespeichert in `agent.db` neben dem Programm. Neu in 2.0:
- **Agent-Token**: nur nötig, wenn im Server `agent_token` gesetzt ist; geht als `X-Agent-Token` mit.
  Ein falsches Token wird im Fenster angezeigt, Meldungen bleiben im Zwischenspeicher.
- **Farbschema**: UniFi (Standard), Hell, Radler Labs, Werte aus `server/static/design/tokens.json`
  (Kopie in `theme.py`, ein Test prüft den Gleichstand).

## Windows 11 24H2: Ortungsfreigabe

Neuere Windows-Versionen geben WLAN-Werte über `netsh` nur frei, wenn die Ortung für
Desktop-Apps erlaubt ist (Einstellungen › Datenschutz und Sicherheit › Ortung). Fehlt sie,
zeigt das Fenster einen Hinweis; gemessen und gemeldet wird trotzdem, nur ohne WLAN-Werte.
Ältere Windows-Versionen liefern keine RSSI-Zeile: dann wird sie aus der Signalqualität
geschätzt (dBm = Signal/2 − 100) und im Fenster mit „≈“ markiert.

## Start und Build

- Aus dem Quellcode: `python agent_gui.py` (Fenster) oder `python agent.py` (ohne Fenster).
  `_paths.py` hängt `../common` ein, damit `ncommon` gefunden wird.
- mDNS-Suche braucht `zeroconf` (in `requirements.txt`); ohne die Bibliothek bleibt nur
  die Eingabe der Adresse.
- EXE: PyInstaller braucht zusätzlich `--paths ..\common --collect-submodules ncommon`
  (Build-Skript gehört zu Paket P9).

## Aufbau

| Datei | Aufgabe |
|---|---|
| `agent.py` | `AgentCore` = Messkern `ncommon.measure.core.MeasureCore` + HTTP-Übertragung, Zwischenspeicher, Server-Status, Marker |
| `agent_gui.py` | Fenster (Tk) mit Statusanzeige, Einstellungen, Kopplung, Tray |
| `pairing.py` | Kopplung: Server per mDNS finden, Adresse prüfen, Code einlösen, Vorgaben holen |
| `status_view.py` | Aufbereitung des Statusbilds für das Fenster (ohne Tk, testbar) |
| `wlan_utils.py` | Verweis auf `ncommon.measure.wlan` (netsh-Auswertung) |
| `tracer.py` | Verweis auf `ncommon.measure.tracer` (Traceroute, Hops, Zielprüfung) |
| `outbox.py` | Zwischenspeicher mit Ziel-Pfad je Eintrag |
| `agent_settings.py` | Einstellungen über `ncommon.settings_store` |
| `theme.py` | Design-Tokens für das Fenster |
| `_paths.py` | macht `ncommon` importierbar |

Gemeinsam mit dem Server genutzt (`common/ncommon`): `ping`, `autostart`, `tray`, `settings_store`,
`floors`, `version` und ab 2.1 die Mess-Bibliothek `measure` (siehe `docs/mess-bibliothek.md`):
Der Server misst seinen eigenen PC damit selbst. Läuft der Agent zusätzlich auf dem Server-PC,
erkennt der Server das an der festen Geräte-ID und meldet „Server misst diesen PC“; der Agent ist
dort dann überflüssig.
