# Update von NightmareCatcher 2.0 auf 2.1

## Kurzfassung

1. NightmareCatcher beenden (Tray-Symbol → Beenden).
2. `NightmareCatcher-Server.exe` durch die 2.1-Version ersetzen, im selben Ordner wie
   `netdiag.db`. Aus dem Quellcode: neuen Stand holen, `pip install -r
   server/requirements.txt`, `python server/run.py`.
3. Starten. Die Datenbank wird beim ersten Start ergänzt (neue Tabellen für Rolle und
   Hochladen, Spalte `imported`); vorher legt das Programm eine Sicherung
   `netdiag.db.v2-backup` an (die Zahl ist die Schema-Version von 2.0).
4. Fertig. Eine bestehende Installation bleibt **Heimnetz-Server** (Server-Modul an),
   sieht keinen Einrichtungsassistenten, und alle Agenten melden weiter.

## Was sich für bestehende Installationen ändert

- **Server-Modul an**: Die Einstellung `server_module_enabled` wird für eine
  bestehende Datenbank auf „an“ gesetzt, damit nichts wegfällt. Nur neue Installationen
  starten in Stufe 1 (nur dieser PC).
- **Oberfläche am Server-PC**: Sie öffnet sich jetzt über ein einmaliges Start-Token
  (Tray-Symbol, eigenes Fenster, Startmenü). Ein altes Lesezeichen auf
  `http://localhost:8000` zeigt die Oberfläche weiter, Einstellungen ändern geht dort
  aber erst nach Öffnen über das Tray-Symbol oder mit Admin-Passwort.
- **Eigenes Fenster**: Ab Werk öffnet sich die Oberfläche im eigenen Fenster
  (WebView2). Wer lieber den Browser will: Einstellungen → Allgemein → „Oberfläche
  öffnen in“.
- **Datenordner**: Das Desktop-Programm legt seine Daten im Ordner der EXE ab, nicht
  mehr im aktuellen Verzeichnis. Lag `netdiag.db` bisher woanders (z. B. weil der
  Autostart in `C:\Windows\System32` startete), die Datei vor dem ersten Start neben die
  EXE legen.
- **Agenten**: 2.0- und 1.4-Agenten melden unverändert weiter (gemeinsames Agent-Token
  oder offen, solange es keines gibt). Neue Agenten werden per Code gekoppelt. Achtung:
  Ab dem ersten **gekoppelten** Agenten nimmt der Server nur noch Agenten mit gültigem
  Token an. Alte Agenten ohne Token vorher auf 2.1 bringen und koppeln, oder am
  Server ein gemeinsames Agent-Token setzen und bei ihnen eintragen.
- **Sicherung**: Der Export enthält ab Werk keine Passwörter und Tokens mehr; mit dem
  Häkchen „mit Zugangsdaten“ wie bisher.

## Neu nutzbar

- **Dauerdienst**: Tray-Menü → „Als Dauerdienst einrichten …“. Die Daten ziehen dabei
  nach `%ProgramData%\NightmareCatcher` um ([dienst.md](dienst.md)).
- **Agenten per Code koppeln**: Einstellungen → Server-Modul → Agenten koppeln.
- **Rollenwechsel**: Ein anderer PC soll Server werden? Siehe
  [rollenwechsel.md](rollenwechsel.md).

## Zurück auf 2.0

2.0 warnt bei einer 2.1-Datenbank (neuere Schema-Version) und läuft weiter, eine
Gewähr dafür gibt es nicht. Sicher ist: Programm beenden, die Sicherung
`netdiag.db.v2-backup` zurück in `netdiag.db` umbenennen. Messungen seit dem Update
fehlen dann.
