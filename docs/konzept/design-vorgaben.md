# Design-Vorgaben für NightmareCatcher (übernommen von udm-wan-speed-monitor 2.0.9)

Quelle: Angaben des Speed-Monitor-Projekts (wanmonitor/theme.py, ui/main_window.py, ui/chart.py, ui/widgets.py), 23.12.2026. Marc: Optik von NightmareCatcher folgt dem Speed-Monitor. Einzelempfehlungen noch nicht von Marc entschieden.

## Themes
Standard „UniFi“ (dunkel), heller Modus „Hell“, optional „Radler Labs“.

| Token | UniFi | Hell | Radler Labs |
|---|---|---|---|
| background | #0b0f17 | #eef1f5 | #080f18 |
| title_bar | #111826 | #ffffff | #0e1623 |
| card | #151c28 | #ffffff | #0e1623 |
| graph_bg | #0f1520 | #f6f8fb | #080f18 |
| grid | #1f2a3a | #dde3eb | #232e3f |
| border | #243145 | #d5dce6 | #3a4c63 |
| text | #e8eef7 | #10161f | #eef2f7 |
| muted | #7b8aa3 | #5b6878 | #8a9aae |
| down | #4797ff | #0a7d32 | #3c88fd |
| up | #7ad3ff | #0067c5 | #65adff |
| ping | #f5a524 | #b45309 | #c8d2de |
| plan | #c084fc | #9333ea | #3a4c63 |
| ok | #34d399 | #059669 | #65adff |
| warning | #fbbf24 | #b45309 | #e5b552 |
| error | #f87171 | #dc2626 | #f2766b |
| accent | #4797ff | #0a7d32 | #3c88fd |

Kontrast: Text ≥ 4,5:1, Nebentext und Kurven ≥ 3:1.

## Schrift
UniFi/Hell: Segoe UI (Web: `"Segoe UI", system-ui, sans-serif`); Radler Labs: Martian Mono (SIL OFL 1.1).
Grundschrift 10 pt, Kartentitel 11 pt fett, große Zahlen fett bis 26 pt, Zeitraum-Knöpfe 9 pt, Achsen 8 pt.

## Abstände, Radien
Kartenradius UniFi 12 px, Hell 10 px, Radler Labs 0; Diagrammfläche halber Kartenradius. Fensterrand 8 px, zwischen Karten 4 px, Spalten in der Karte 12 px. Flach, keine Schatten.

## Karten
Kopfzeile: fetter Name, Nebeninfo in muted, rechts Status-Chip. Darunter große Kennzahlen mit 5 px Balken (ab 70 % warning, ab 90 % error). Dann Diagramm, schmaler Ping-Verlauf, Fußzeile.

## Diagramme
Gefüllte Fläche (Download 28 %, Upload 18 % Deckkraft), Linien 2 px rund, geglättet, 4 Rasterlinien in grid, Grenzlinie gestrichelt in plan. Zeiträume 5m, 1h, 24h, 7d, 30d.

## Navigation
Schmale Leiste oben in title_bar: links Menü + App-Name, Seitenwahl; rechts Zeiträume als flache Textknöpfe ohne Rahmen, Hover 10–12 % text eingemischt. Unten Statuszeile in muted. Keine Seitenleiste.

## App-Icon
Wie „Tacho“ des Speed-Monitors (PR 35 dort, ungemergt): Kachel 256 px, Radius 54, Verlauf senkrecht #121c2c → #070d16, Rand 4 px #2a3850, Strich 24 px runde Enden, Blautöne #3c88fd → #65adff, Weiß #eef2f7. Flach, ohne Text. NightmareCatcher bekommt ein eigenes Motiv (Vorschlag: Netz/Knoten oder Traumfänger) im selben Stil.
