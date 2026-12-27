# Dauerdienst (Stufe 2, Paket P16)

Ohne Dienst startet NightmareCatcher erst, wenn sich jemand anmeldet (Autostart über
den Run-Key). Für einen Heimnetz-Server, der rund um die Uhr misst und meldet, läuft
dieselbe EXE als **Windows-Dienst**: Er startet beim Hochfahren, ohne Anmeldung.

## Einrichten

- **Tray-Menü:** „Als Dauerdienst einrichten …“. Windows fragt nach Administratorrechten.
  Das Programm stoppt seinen Kern, richtet den Dienst ein, zieht die Daten um und
  wird danach zum Tray-Client.
- **Oberfläche (P15):** `POST /api/v2/admin/service/install` löst dieselbe Übergabe aus
  (nur am PC selbst, mit Sitzung). `GET /api/v2/admin/service` liefert den Stand.
- **Kommandozeile** (PowerShell als Administrator):

  ```
  NightmareCatcher-Server.exe service install --from-dir "C:\Pfad\zum\alten\Ordner"
  NightmareCatcher-Server.exe service status|start|stop|restart
  NightmareCatcher-Server.exe service uninstall [--keep-data]
  ```

  Optionen von `install`: `--ui-user DOMÄNE\Name` (wer Tray/Fenster nutzen darf, Standard:
  der aufrufende Nutzer), `--account local-system` (statt des virtuellen Kontos, siehe
  unten), `--no-firewall`, `--no-start`. Ergebnisse stehen auch in
  `%ProgramData%\NightmareCatcher\service-admin.log`. Exit-Codes: 0 ok, 1 Fehler,
  2 keine Administratorrechte, 3 Desktop-Programm läuft noch.

## Was `install` macht

| Schritt | Ergebnis |
|---|---|
| Programm kopieren | `%ProgramFiles%\NightmareCatcher\NightmareCatcher-Server.exe`. Ein Dienst läuft nie aus einem Ordner, in den der Nutzer schreiben kann. |
| Daten umziehen | `config.yaml` und die DB (Pfad laut alter config.yaml) nach `%ProgramData%\NightmareCatcher`. Kopie über die SQLite-Sicherungs-API, danach Integritätsprüfung. Die alte DB heißt dann `netdiag.db.im-dienst`, daneben liegt `DATEN-IM-DIENST.txt`. Liegt im Ziel schon eine DB, wird nichts überschrieben. Scheitert ein späterer Schritt, wird alles zurückgedreht. |
| Dienst anlegen | Name `NightmareCatcher`, Start **automatisch**, Konto **`NT SERVICE\NightmareCatcher`** (virtuelles Konto ohne Admin-Rechte), Wiederanlauf nach 5 s, 15 s, 60 s (Zähler nach 24 h zurück), auch bei Ende mit Fehlercode. |
| Rechte am Datenordner | Vererbung aus, nur SYSTEM und Administratoren (voll), Dienstkonto (ändern), einrichtender Nutzer (lesen). Andere Nutzer des PCs sehen weder DB noch Zugangsdaten. |
| Firewall | Regel „NightmareCatcher Server“ für das Programm, TCP-Port aus config.yaml, nur privates Netz/Domäne. Wirkt nur mit Server-Modul; ohne lauscht der Kern nur auf 127.0.0.1. |
| Starten | wartet, bis der Dienst läuft und auf dem Port antwortet. |

`uninstall` stoppt und löscht den Dienst, entfernt die Firewall-Regel, kopiert die DB
zurück in den alten Ordner (falls bekannt; `--keep-data` verhindert das) und lässt den
Datenordner als Sicherung stehen.

## Startadapter über demselben Kern

```
run.py ─┬─ service …        → launch/service_admin.py  (Verwaltung, braucht Admin)
        ├─ --service        → launch/winservice.py     (vom Dienststeuerungs-Manager)
        └─ (sonst)          → launch/desktop.py        (Tray + Browser)
                                   │
            beide ──────────────► launch/core.py CoreRunner (DB, App, Bindung je Stufe, Neubinden)
```

- **Datenordner** (`launch/paths.py`): Dienst `%ProgramData%\NightmareCatcher`, Desktop der
  Ordner der EXE (aus dem Quellcode: aktuelles Verzeichnis), `NC_DATA_DIR` übersteuert.
  Früher galt beim Desktop das aktuelle Verzeichnis; beim Autostart über den Run-Key
  ist das oft `System32`, deshalb jetzt der EXE-Ordner (beim Doppelklick derselbe).
- Der Dienst nutzt immer `netdiag.db` in seinem Datenordner, auch wenn eine alte
  config.yaml auf einen anderen Pfad zeigt.
- Ist ein Dienst eingerichtet, startet das Desktop-Programm **keinen eigenen Kern**,
  sondern nur das Tray-Symbol („Dashboard öffnen“, Dienst-Zustand, „Dienst neu
  starten“ per UAC, „Tray-Symbol beenden“). `--no-service-client` erzwingt den alten Weg.
- Im Dienst meldet `GET /api/v2/admin/autostart` `{"service": true, "supported": false}`:
  Der Run-Key des Dienstkontos wäre wirkungslos, der Dienst startet ohnehin mit Windows.

## Wie Tray und Fenster an eine Sitzung kommen

Start-Tokens liegen nur im Speicher des Kerns (P11, `core/session.py`). Für Clients in
einem anderen Prozess legt der Kern beim Start in seinen Datenordner:

- `ui-key`: Geheimnis, bleibt über Neustarts gleich. Im Dienst-Datenordner lesbar nur für
  SYSTEM, Administratoren, Dienstkonto und den einrichtenden Nutzer.
- `runtime.json`: Port, PID, Startart, Version.

```
POST http://127.0.0.1:<port>/session/launch
X-NC-UI-Key: <Inhalt von ui-key>
(kein Origin-Header)
→ 200 {"launch_url": "http://127.0.0.1:<port>/session/start?launch_token=…"}
```

Abgelehnt (403 `launch_denied`) werden: falscher/fehlender Schlüssel, Anfragen von
anderen Geräten, Anfragen mit Origin-Header (also jede Webseite im Browser). In Python:
`nc.launch.uikey.launch_url_from(data_dir)`. **Für P15:** Das eigene Fenster holt sich
so seine Start-Adresse (Desktop: Datenordner = EXE-Ordner; Dienst:
`paths.program_data_dir()`); kein Token auf der Kommandozeile nötig.

## Getestet

- Linux-CI (pytest, `tests/p16`): Datenordner, Umzug und Rückweg, alle sc/icacls/netsh-
  Befehle, Ablauf von install/uninstall samt Rücknahme bei Fehlern, `/session/launch`,
  Dienst-Endpunkte, CoreRunner als echter Server im Dienst-Modus.
- Windows-CI (`tests/windows/service_smoke.py`, echter Dienst auf dem GitHub-Runner):
  Einrichten mit Umzug, Konto/Autostart/Wiederanlauf/Rechte, Start-Adresse und Admin-API,
  erster Messdurchlauf und laufende Mess-/Alarm-Loops, Absturz → automatischer Neustart,
  Tray-Client neben dem Dienst, stop/start, Entfernen mit Rückkopie.

## Nur am echten PC prüfbar (Abnahme durch Marc)

1. **Neustart ohne Anmeldung:** Dienst einrichten, PC neu starten, nicht anmelden. Vom
   Handy (Server-Modul an) die Oberfläche öffnen: Übersicht zeigt frische Werte,
   „Letzte Messung“ nach dem Neustart.
2. **Alarm ohne Anmeldung:** Im Zustand von 1. eine Störung auslösen (z. B. Netzwerkkabel
   eines überwachten Geräts ziehen) und prüfen, dass Mail/Push ankommt.
3. **WLAN-Werte im Dienst:** Unter dem Dienstkonto kann Windows 11 24H2 SSID/BSSID wegen
   der Ortungsfreigabe verweigern (`wlan_problem: location_permission` in
   `/api/v2/local/status`). Dann `service install --account local-system` probieren
   oder auf dem Server-PC einen Agenten laufen lassen.
4. **Tray-Menü** „Als Dauerdienst einrichten …“ mit UAC-Abfrage, danach öffnet sich die
   Oberfläche über den Dienst.
