# Update von NightmareCatcher 1.4 auf 2.0

## Kurzfassung

1. Server beenden (Tray-Symbol → Beenden).
2. `NightmareCatcher-Server.exe` durch die 2.0-Version ersetzen, im selben Ordner
   wie `netdiag.db`. Aus dem Quellcode: neuen Stand holen, `pip install -r
   server/requirements.txt`, `python server/run.py`.
3. Server starten. Die Datenbank wird beim ersten Start automatisch auf 2.0
   umgestellt. Vorher legt der Server eine Sicherung `netdiag.db.v0-backup` an.
4. Oberfläche öffnen (`http://<server-ip>:8000`). Einstellungen liegen jetzt unter
   `/#/settings`; ein alter Lesezeichen-Link auf `/settings` leitet dorthin.
5. Agenten nach und nach auf 2.0 aktualisieren (EXE ersetzen). Das muss nicht
   gleichzeitig passieren.

## Was übernommen wird

- Alle Messungen, Ereignisse, UniFi-Gerätestände und Etagen-Zuordnungen.
- Alle Einstellungen: UniFi-Zugang, Schwellwerte, Ping-Ziele, Geräte-Wächter,
  Mail, Admin-Passwort. Werte, die du nie geändert hast, folgen weiter der
  Empfehlung (auch neuen Empfehlungen von 2.0).
- Neue Einstellungen (API-Key, Speed-Monitor, Benachrichtigungen, MQTT,
  Tachos) starten mit der Empfehlung bzw. ausgeschaltet.

## Was wegfällt

- Speedtest-Automatik, Speedmeter und Speedtest-Verlauf. Dafür gibt es den
  udm-wan-speed-monitor; die Kopplung steht im README unter „Speed-Monitor
  koppeln“. Die Einstellungen `wan_max_mbps`, `throughput_poll_seconds`,
  `speedtest_interval_hours` und `speedtest_warn_percent` haben keine Wirkung mehr.
- Die alte Übersicht und die alte Einstellungen-Seite.
- v1-Lesepfade der alten Übersicht und die v1-Admin-Pfade (Liste im
  CHANGELOG). Wer eigene Skripte darauf hatte, nimmt die `/api/v2/…`-Gegenstücke
  aus `docs/api-v2.md`.

## Was sich beim Zugangsschutz ändert

Am Server-PC sind die Einstellungen nur noch ohne Passwort änderbar, wenn die
Oberfläche über `http://localhost:8000` oder `http://127.0.0.1:8000` geöffnet
ist (das Tray-Symbol tut das). Über die LAN-IP fragt auch der Server-PC nach dem
Admin-Passwort. Geräte-Wächter-Hosts mit ungültigen Zeichen (z. B. `_`) müssen vor
dem nächsten Speichern korrigiert werden.

## Alte Agenten am neuen Server

v1.4-Agenten melden weiter über `/api/report` und laufen ohne Änderung. Ihnen
fehlen die neuen Funktionen: WLAN-Werte, Traceroute, Befehlskanal und der
Marker-Auftrag. Setzt du im Server ein **Agent-Token**, nimmt er nur noch Agenten
an, die es mitschicken, also nur 2.0-Agenten. Erst alle Agenten aktualisieren,
dann das Token setzen.

## Empfohlen nach dem Update

- UniFi: zusätzlich einen API-Key eintragen (Rückfall) und „Verbindung testen“.
- Speed-Monitor koppeln (Prometheus-Adresse, Webhook-Token, home-health).
- Einen Benachrichtigungskanal einrichten und „Test senden“.
- Agent-Token setzen, sobald alle Agenten auf 2.0 sind.

## Zurück auf 1.4

Server beenden, die 1.4-EXE wieder einsetzen und `netdiag.db` durch die Sicherung
`netdiag.db.v0-backup` ersetzen (vorher die WAL-Dateien `netdiag.db-wal` und
`netdiag.db-shm` löschen). Daten, die 2.0 seitdem gesammelt hat, gehen dabei verloren.
