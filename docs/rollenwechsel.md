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
2. **Ein anderer PC wird Server**: Am neuen Server unter Einstellungen → Server-Modul →
   „Agenten koppeln“ einen Code erzeugen. Am bisherigen PC unter Einstellungen →
   Server-Modul → „Rollenwechsel“ den Server suchen lassen (mDNS) oder seine Adresse
   eintragen, den 6-stelligen Kopplungscode eingeben, „Verbindung prüfen“, „An Server
   übergeben“. Der PC koppelt sich dabei wie ein Agent und bekommt ein eigenes Token
   (der Code wird erst beim Übergeben eingelöst, die Prüfung lässt ihn stehen). Statt
   des Codes geht weiter das gemeinsame Agent-Token aus 2.0. Dann:
   - Rolle `agent`, die eigene Auswertung ruht sofort (siehe unten).
   - Die Historie wird einmalig hochgeladen, im Hintergrund, wiederaufnehmbar.
   - Die Daten bleiben zusätzlich auf diesem PC (kein Löschen).
3. **Zurück**: „Wieder selbst auswerten“ setzt die Rolle auf `standalone`; alle
   Loops laufen wieder an. Hochgeladene Daten bleiben auf beiden Seiten.

Ein PC mit eingeschaltetem Server-Modul kann nicht Agent werden (409). Ist das
Server-Modul an, gilt immer `standalone`, auch wenn noch `agent` gespeichert ist.

## Regel 1: ein UniFi-Abfrager

Hinweis statt Automatik (P17): In Stufe 1 sucht der Loop `server_discovery` alle 5 Minuten
per mDNS nach einem Heimnetz-Server (`ncommon.discovery`). Gefundene Server stehen in
`GET /api/v2/meta/capabilities` unter `network_servers`; die Oberfläche zeigt dann
„Heimnetz-Server gefunden“ mit „Anschließen …“ (Einstellungen → Server-Modul →
Rollenwechsel, Adresse vorausgefüllt). Ohne Bestätigung fragen bis dahin beide UniFi ab.
Mit Server-Modul oder als Agent wird nicht gesucht.

Als `agent` ruhen alle Hintergrund-Loops außer `prune`, `update_check`,
`history_upload` und `local_measure`: UniFi-Abfrage, Dauerping, Diagnose,
Benachrichtigungen, Mail-Berichte, MQTT und Speed-Monitor-Brücke. Durchgesetzt
zentral in der Loop-Aufsicht (`core/registry.py`, `set_loop_gate`), die Pakete
selbst wissen nichts davon. Ein ruhender Loop zählt nicht als Absturz und steht in
`GET /api/v2/admin/loops` mit `"paused": true`.

Die Messung an diesem PC (`local_measure`) läuft weiter, meldet aber per HTTP an
den Server (`POST /api/report` mit Agent-Token und der festen Geräte-ID, Aufträge
über `/api/v2/agent/commands`), nicht mehr in die eigene Datenbank. Ist der Server
kurz weg, hält sie bis zu 500 Meldungen im Speicher und liefert sie nach. Ein
Messkern aus der Zeit vor dem Wechsel schreibt nichts mehr; der Stand fürs
Hochladen wartet, bis er ersetzt ist (nächster Durchlauf).
Der eigenständige Speed-Monitor fragt UniFi weiter selbst ab (WAN), die Regel gilt
nur unter den NightmareCatcher-Instanzen.

## Hochladen der Historie

Nach dem Wechsel wartet der Loop `history_upload`, bis die ruhenden Loops wirklich
beendet sind (auch ihr Aufräumen), und hält erst dann je Tabelle die höchste `rowid`
fest (`upload_upto` in `role_state`); hochgeladen wird bis dorthin. So fehlt keine
Messung, die kurz nach dem Klick noch gespeichert wurde. Das Ereignis über den
Wechsel selbst wird nicht hochgeladen. Dann fragt der Loop den Server, was er schon
hat (`GET /api/v2/migration/history`), und schickt den Rest in Stapeln (höchstens
500 Zeilen, etwa 300 KB). Der Server merkt sich je Quell-PC und Tabelle die höchste
übernommene `rowid` und deren Zeit. Wiederholungen sind trotzdem harmlos: jede
Zeile wird zusätzlich über ihren Schlüssel verglichen. Bestand geht bei jedem
Versuch ganz hoch (klein). Hat der PC rowids einer Tabelle neu vergeben (Tabelle war
leer und füllt sich wieder), beginnt der Upload dieser Tabelle mit `restart` von vorn.
Jeder Wechsel von Ziel oder Rolle beginnt eine neue Upload-Sitzung; ein noch
laufender alter Versuch bricht ab und schreibt nichts mehr. Fehlversuche: neuer
Versuch nach 1, 2, 4 … bis 30 min. Falsches Token oder Ziel ohne Server-Modul
stoppen bis „Erneut hochladen“.

| Art | Tabellen | Übernahme auf dem Server |
|---|---|---|
| Bestand | `unifi_devices`, `device_floor_map`, `clients`, `topology_links` | fehlende kommen dazu, vorhandene behält der Server (Clients: frühestes erstes / spätestes letztes Sehen, „bekannt“ bleibt; UniFi-Geräte ohne Betriebszustand, den liefert die eigene Abfrage) |
| Messreihen | `traceroutes`, `incidents`, `events` (+ Fall-Verknüpfungen, die jedes Ereignis mitbringt), `measurements` | außer der Server hat genau diesen Eintrag schon (Zeitpunkt + Gerät + Ziel bzw. Text). Störungsfälle werden über Quell-PC + Quell-ID wiedererkannt (`history_import_ids`, ihr Titel ändert sich). `traceroute_id`/`incident_id` in Ereignis-Details werden auf die neuen IDs des Servers umgeschrieben |
| Zeitreihen aus UniFi/Dauerping | `client_samples`, `wan_context`, `ping_history`, `lan_throughput`, `lan_throughput_5m` | nur die Zeit **vor** dem ersten eigenen Wert des Servers (übernommene Durchsatz-Rohwerte unterhalb der Verdichtungs-Marke werden beim Abschluss zu 5-min-Werten verdichtet, soweit es dort noch keine gibt) und nicht in einem Zeitraum, den schon ein anderer Quell-PC gefüllt hat; gleiche Zeile nie doppelt. Die Grenze gilt je Tabelle für alle Quell-PCs (`history_gapfill_bounds`), ermittelt vor dem ersten Import (ohne übernommene Zeilen); hatte der Server noch nichts, wird sie beim ersten Abschluss fest. Eigene WLAN-Werte eines PCs (`client_samples` mit Quelle `agent`) nur per Schlüssel entdoppelt |

Nicht hochgeladen: Einstellungen (Zugangsdaten, gehören zum PC), Agent-Aufträge,
Benachrichtigungs-Protokoll, alte Speedtest-Tabelle.

Übernommene Ereignisse tragen `events.imported = 1` (Feld `imported` in den
Ereignis-Antworten). Alles, was den aktuellen Zustand zeigt, lässt sie weg
(`live_only` in `repo_events`): Diagnose, MQTT/Home Assistant, Ampel
(`/api/health-summary`), Heimnetz-Zustand für den Speed-Monitor, Mail-Bericht. Im
Verlauf und in den Mustern bleiben sie. Ebenso `measurements`, `lan_throughput` und `wan_context`:
Diese Zeilen erscheinen im Verlauf, zählen für die Diagnose aber nicht als aktueller
Zustand, auch wenn sie nur Minuten alt sind. Sie lösen keine Benachrichtigung aus, die Diagnose und der
Mail-Bericht lassen sie aus. Offene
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
