# App-Icon NightmareCatcher

Motiv: ein Traumfänger, der zugleich ein Heimnetz ist. Ring mit Netzmaschen,
weißer Mittelknoten, drei hängende Fäden mit Knoten (Geräte im Netz).
Kachel und Farben wie das Icon des Speed-Monitors: 256 px, Radius 54,
Verlauf senkrecht `#121c2c` → `#070d16`, Rand 4 px `#2a3850`, Ring 24 px mit
runden Enden, Blau `#3c88fd` → `#65adff`, Weiß `#eef2f7`. Flach, ohne Text.

| Datei | Zweck |
|---|---|
| `nightmarecatcher.svg` | Quelle (einzige Datei, die von Hand geändert wird) |
| `png/nightmarecatcher-<px>.png` | Gerenderte Größen 16–512 px (Tray, Web, Doku) |
| `nightmarecatcher.ico` | Windows-Icon für beide EXEs (16–256 px, jede Größe einzeln gerendert) |

Neu erzeugen nach einer Änderung am SVG:

```
node assets/icon/render_png.js     # braucht Playwright mit Chromium
python assets/icon/build_ico.py    # braucht Pillow
```

Die Build-Skripte `server/build_exe.ps1` und `agent/build_exe.ps1` binden das
ICO als EXE-Icon ein und legen `png/nightmarecatcher-64.png` als
`assets/nightmarecatcher-64.png` in die EXE (für das Tray-Symbol).
