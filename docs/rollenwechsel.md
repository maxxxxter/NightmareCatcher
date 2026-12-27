# Rollenwechsel ohne Datenverlust (ab 2.1, Paket P14)

Konzept 2.1, Regel 1 und 2. Ein NightmareCatcher hat eine von zwei Rollen
(`server/nc/core/role.py`):

| Rolle | Bedeutung |
|---|---|
| `standalone` (ab Werk) | wertet selbst aus: Stufe 1 (nur dieser PC) oder Stufe 2 (Heimnetz-Server), siehe `core/capabilities.py` |
| `agent` | ein **anderer** PC ist Heimnetz-Server; dieser PC meldet dorthin, die eigene Auswertung ruht |

## Die drei Fälle

1. **Server-Modul am selben PC einschalten** (Stufe 1 → 2): nichts zu tun. Die lokale
   Datenbank *ist* die Server-Datenbank, alle Daten bleiben, wo sie sind.
2. **Ein anderer PC wird Server**: Am bisherigen PC unter Einstellungen →
   Server-Modul → „Rollenwechsel“ Adresse und Agent-Token des neuen Servers eintragen,
   „Verbindung prüfen“, „An Server übergeben“. Dann:
   - Rolle `agent`, die eigene Auswertung ruht sofort (siehe unten).
   - Die Historie wird einmalig hochgeladen, im Hintergrund, wiederaufnehmbar.
   - Die Daten bleiben zusätzlich auf diesem PC (kein Löschen).
3. **Zurück**: „Wieder selbst auswerten“ setzt die Rolle auf `standalone`; alle
   Loops laufen wieder an. Hochgeladene Daten bleiben auf beiden Seiten.

Ein PC mit eingeschaltetem Server-Modul kann nicht Agent werden (409). Ist das
Server-Modul an, gilt immer `standalone`, auch wenn noch `agent` gespeichert ist.

## Regel 1: ein UniFi-Abfrager

Als `agent` ruhen alle Hintergrund-Loops außer `prune`, `update_check` und
`history_upload`: UniFi-Abfrage, eigene Messung, Dauerping, Diagnose,
Benachrichtigungen, Mail-Berichte, MQTT und Speed-Monitor-Brücke. Durchgesetzt
zentral in der Loop-Aufsicht (`core/registry.py`, `set_loop_gate`), die Pakete
selbst wissen nichts davon. Ein ruhender Loop zählt nicht als Absturz und steht in
`GET /api/v2/admin/loops` mit `"paused": true`.

Die eigene Messung dieses PCs übernimmt dann der Agent (P13: gekoppelt, schlank).
Der eigenständige Speed-Monitor fragt UniFi weiter selbst ab (WAN), die Regel gilt
nur unter den NightmareCatcher-Instanzen.

## Hochladen der Historie

Beim Wechsel merkt sich der PC je Tabelle die höchste `rowid` (`upload_upto` in
`role_state`); hochgeladen wird bis dorthin. Der Loop `history_upload` fragt den
Server, was er schon hat (`GET /api/v2/migration/history`), und schickt den Rest in
Stapeln (höchstens 500 Zeilen, etwa 300 KB). Der Server merkt sich je Quell-PC und
Tabelle die höchste übernommene `rowid`; ein wiederholter Stapel trägt nichts doppelt
ein. Fehlversuche: neuer Versuch nach 1, 2, 4 … bis 30 min. Falsches Token oder Ziel
ohne Server-Modul stoppen bis „Erneut hochladen“.

| Art | Tabellen | Übernahme auf dem Server |
|---|---|---|
| Bestand | `unifi_devices`, `device_floor_map`, `clients`, `topology_links` | fehlende kommen dazu, vorhandene behält der Server (Clients: frühestes erstes / spätestes letztes Sehen, „bekannt“ bleibt) |
| Messreihen | `events`, `incidents` (+ Verknüpfungen), `measurements`, `traceroutes` | außer der Server hat genau diesen Eintrag schon (Zeitpunkt + Gerät + Ziel bzw. Text) |
| Zeitreihen aus UniFi/Dauerping | `client_samples`, `wan_context`, `ping_history`, `lan_throughput`, `lan_throughput_5m` | nur die Zeit **vor** dem ersten eigenen Wert des Servers (Grenze beim ersten Stapel festgelegt) |

Nicht hochgeladen: Einstellungen (Zugangsdaten, gehören zum PC), Agent-Aufträge,
Benachrichtigungs-Protokoll, alte Speedtest-Tabelle.

Übernommene Ereignisse lösen keine Benachrichtigung und keine Diagnose aus. Offene
Störungsfälle des alten PCs kommen geschlossen an. Zum Abschluss schreibt der Server
ein Ereignis „Historie von '…' übernommen: N Einträge“.

## Schnittstellen für andere Pakete

- **Kopplung (P13)**: nach erfolgreicher Kopplung eines bisher lokalen PCs
  `nc.core.role.switch_to_agent(server_url, agent_token, server_name)` aufrufen, statt
  Adresse und Token von Hand einzugeben. Der Agent-Token ist der, den der Server bei
  der Kopplung ausstellt; der Upload schickt ihn als `X-Agent-Token`.
- **Oberfläche (P15)**: `GET /api/v2/role` sagt, ob dieser PC Agent ist
  (`role`, `upstream.url`). Die Seiten können dann auf den Server verweisen.
- **Windows-Dienst (P16)**: nichts Besonderes; der Zustand liegt in der Datenbank
  (`role_state`), nicht in Dateien.

## Ungetestet

- Echte zwei Windows-PCs im Heimnetz (Firewall, mDNS); getestet mit zwei echten
  Server-Prozessen auf einem Rechner (`tests/e2e/test_p14_rollenwechsel.py`).
- Sehr große Datenbanken (mehrere 100 MB): Dauer des Hochladens.
