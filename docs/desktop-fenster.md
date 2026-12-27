# Oberfläche öffnen: eigenes Fenster oder Browser (P15)

Stand 2.1. Code: `server/nc/desktop/launcher.py` (Hauptprozess), `server/nc/desktop/window.py`
(Fenster-Prozess), Aufruf in `server/run.py`.

## Ablauf

```
Tray „Dashboard öffnen“ / Programmstart
  └─ UiLauncher.open()
       ├─ ui_open_mode = browser          → webbrowser.open(launch_url())
       ├─ Fenster läuft schon              → stdin: {"cmd": "show"}  (nach vorn holen)
       └─ sonst: Popen([<EXE>, "--window"])   bzw. [python, run.py, "--window"], ohne Konsole
            stdin  1. Zeile: {"url": launch_url(), "title": …, "background": …}
            stdout "ready"            → fertig
                   "fail <grund>"     → Browser mit frischem Start-Token
                   Prozessende/30 s   → Browser
```

- **Token nicht auf der Kommandozeile.** Die Start-Adresse enthält das einmalige Start-Token
  (120 s, core.session). Sie geht nur über stdin an den Fenster-Prozess. Die Web-Ansicht
  tauscht es wie ein Browser über `/session/start` gegen das Cookie `nc_session`
  (`private_mode`: Cookies nur im Speicher des Fensters).
- **Nur WebView2.** pywebview würde ohne WebView2-Laufzeit still auf den alten IE-Renderer
  (mshtml) wechseln. Das Fenster bricht dann mit `fail no_webview2` ab, der Browser öffnet sich.
  Andere Gründe: `no_pywebview`, `bad_url` (nur `http://127.0.0.1|localhost|[::1]:<port>`),
  `bad_handshake`, `start <Fehler>`, `closed_before_ready`.
- **Ein Fenster.** Ein zweites „Dashboard öffnen“ holt das vorhandene Fenster nach vorn.
  Ist das Fenster in dieser Sitzung einmal gescheitert, nimmt der Launcher bis zum
  Programmende gleich den Browser.
- **Ende.** Tray „Beenden“ ruft `close()` (stdin `{"cmd": "quit"}`, nach 3 s `kill`).
  Stirbt der Hauptprozess, schließt sich das Fenster, sobald stdin endet.
- „Im Browser öffnen“ im Menü des Fensters ruft `POST /api/v2/meta/ui/open-browser`;
  der Hauptprozess öffnet den Browser mit frischem Start-Token.

## Für den Dienst-Fall (P16)

Der Launcher braucht nur eine Funktion, die eine Start-Adresse liefert:

```python
from nc.desktop.launcher import UiLauncher
launcher = UiLauncher(launch_url=hole_start_adresse_vom_dienst, mode=lambda: "window")
launcher.open(); …; launcher.close()
```

Läuft der Kern als Windows-Dienst, kann der Tray-Prozess die Start-Adresse nicht selbst
erzeugen (das Start-Token lebt im Dienst-Prozess). P16 reicht dafür eine eigene Funktion
herein (z. B. Abruf über einen lokalen, nur für den angemeldeten Nutzer lesbaren Kanal).
`command=` erlaubt einen anderen Fenster-Befehl, falls der Tray eine eigene EXE wird.
`register=True` (Standard) macht den Launcher für `POST /api/v2/meta/ui/open-browser`
bekannt; im Dienst-Prozess gibt es keinen, der Endpunkt antwortet dann 409.

## Paket

pywebview 6.2.1 + pythonnet 3.2 + clr_loader + bottle + proxy_tools: rund 1,2 MB als Wheels,
4,3 MB entpackt (gemessen am 27.12.2026, win_amd64/py3.12). Der Windows-Build gibt die
EXE-Größe aus und probiert das Fenster (Schritt „Eigenes Fenster probieren“, nur Info).

Erster Windows-Build (GitHub, windows-latest, 27.12.2026): Server-EXE 27,3 MB, der
Fenster-Prozess der gebauten EXE meldet `ready` (WebView2 lädt).

## Ungetestet

Am echten PC noch nicht ausprobiert: Bedienung des Fensters, Verhalten ohne
WebView2-Laufzeit, MSIX-Paket, Fokus/Vordergrund beim zweiten Öffnen.
