# NightmareCatcher 2.1: Ein Kern, drei Ausbaustufen (Server optional)

Stand 27.12.2026. Baut auf Konzept 2.0 (PR 16) und der Prüfung in Abschnitt 12 von nightmarecatcher-2-konzept.md auf. Geht auf Marcs Vorschlag ein: Server optional, der Nutzer entscheidet. An zwei Stellen weicht es begründet ab (siehe „Abweichungen“).

## Leitsatz
Ein Programm, das ohne Einrichtung auf einem PC sofort nützt und mit einem Schalter zum Heimnetz-Server wird. Kein zweites Produkt, kein zweiter Code-Pfad.

## Ausbaustufen

| Stufe | Wer | Was läuft | Was der Nutzer tut |
|---|---|---|---|
| **1 Lokal** (Standard) | ein PC | Kern auf 127.0.0.1, eigene Messung im selben Prozess, UniFi direkt, Oberfläche im Browser/Fenster, Benachrichtigungen solange die App läuft | installieren, UniFi-Zugang eintragen |
| **2 Server-Modul** (Opt-in) | ein dauerhaft laufender PC | derselbe Kern, offen im Heimnetz, Autostart als Dauerdienst, Zugangsschutz, nimmt Agenten an, einziger UniFi-Abfrager | Schalter „Dieses Gerät ist der Heimnetz-Server“ |
| **3 Agenten** | weitere PCs | schlanker Messdienst mit Tray-Symbol, ohne eigene Auswertung | Agent installieren, Kopplungscode vom Server eingeben |

## Was in welcher Stufe geht

- **Hart an Stufe 2 gebunden (nicht aktivierbar ohne Server):** weitere Agenten und Befehlskanal; Zugriff von anderen Geräten (Handy, Browser); Mail-Berichte und Alarme rund um die Uhr.
- **Lokal eingeschränkt, mit Server voll:** Diagnose (lokal: eigener PC + UniFi, mit Server: Etagenvergleich), Geräte-Wächter, Tachos, Muster/Heatmap (lokal mit Lücken, wenn der PC aus ist). Die Oberfläche zeigt dann „Volle Funktion mit Server-Modul“ statt eines gesperrten Knopfs.
- **Immer lokal:** WLAN-Telemetrie und Traceroute des eigenen PCs, UniFi-Detektoren, Brücke zum Speed-Monitor, Einstellungen.

## Regeln

1. **Ein UniFi-Abfrager.** Ist ein Server im Netz aktiv, fragt nur er UniFi ab. Lokale Apps und Agenten holen Daten beim Server. Verhindert Rate-Limits und Login-Sperren am Controller.
2. **Rollenwechsel ohne Datenverlust.** Beim Einschalten des Server-Moduls bleibt die lokale Datenbank die Server-Datenbank (gleicher PC). Wird ein anderer PC Server, lädt der bisherige seine Historie einmalig hoch und wird Agent.
3. **Kopplung statt URL-Eintippen.** Server zeigt einen 6-stelligen Code; Agent findet den Server per mDNS oder Eingabe der Adresse und erhält beim Koppeln sein Agent-Token.
4. **Lokal = keine Angriffsfläche.** Stufe 1 bindet nur 127.0.0.1, braucht weder Passwort noch Token noch Firewall-Freigabe.
5. **Speed-Monitor bleibt Herr über das WAN** (Option A unverändert).

## Zusammenspiel mit dem Speed-Monitor
- **Kurzfristig (ohne Umbau dort):** Speed-Monitor zeigt eine native Karte „Heimnetz“ aus `GET /api/v2/home-health` und öffnet per Klick die NightmareCatcher-Oberfläche. NightmareCatcher holt WAN-Werte per Prometheus.
- **Später, als Modul:** Nur Stufe 1 wandert in den Speed-Monitor (gemeinsamer `unifi_core`, eine UniFi-Sitzung). Der Server bleibt eine eigene EXE, weil ein im Netz offener Dauerdienst in einem Store-Paket schwierig ist (Firewall, Hintergrundbetrieb).
- **Vorher zu klären mit dem Speed-Monitor-Projekt:** Kann dessen Oberfläche eine Web-Ansicht einbetten? Wenn nein, bleibt es bei Karte + Absprung.

## Abweichungen von Marcs Vorschlag und warum
1. **Server-Modul als Schalter im selben Programm, nicht als getrennte Software.** Zwei Programme heißen doppelter Code, doppelte Tests und zwei Datenbanken. PR 16 kann die Bindung schon über die Einstellungen steuern; der Schalter ist wenig Arbeit.
2. **Nicht alles, was vom Server profitiert, wird gesperrt.** Die meisten Funktionen nützen lokal schon, nur weniger. Sperren würde Stufe 1 so leer machen, dass sie sich kaum von UniFis eigenen Werkzeugen unterscheidet. Gesperrt wird nur, was ohne Server technisch nicht geht.

## Umsetzung nach PR 16 (Pakete, konfliktfrei)
- **P11 Rollen-Schalter:** `server_module_enabled` (ab Werk aus), Bindung 127.0.0.1 vs. LAN, Zugangsschutz nur in Stufe 2, Sperr- und Hinweis-Logik zentral (`core/capabilities.py`, Endpunkt `GET /api/v2/meta/capabilities`).
- **P12 Lokale Messung im Prozess:** Agent-Messkern als Bibliothek (`ncommon/measure`), in Stufe 1 als Loop im Server-Prozess.
- **P13 Kopplung und Agent schlank:** Kopplungscode, mDNS, Agent ohne eigene Auswertung.
- **P14 Rollenwechsel/Migration:** Historie hochladen, ein UniFi-Abfrager.
- **P15 Oberfläche:** Hinweise „Volle Funktion mit Server-Modul“, Einrichtungsassistent beim ersten Start (Stufe wählen).
- **Im Speed-Monitor-Projekt:** Karte „Heimnetz“ (dort zu entscheiden).

## Offene Fragen an Marc
- Einverstanden mit den zwei Abweichungen?
- Soll Stufe 1 ein eigenes Fenster bekommen (eingebettete Web-Ansicht) oder reicht der Browser?
