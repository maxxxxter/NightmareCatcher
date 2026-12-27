"""Desktop-Teil: Oberfläche im eigenen Fenster oder im Browser öffnen (P15).

- ``launcher.UiLauncher``: im Hauptprozess (Tray). Öffnet das eigene Fenster als
  zweiten Prozess (dieselbe EXE mit ``--window``) und fällt auf den Browser zurück.
- ``window.main()``: im Fenster-Prozess. pywebview mit WebView2 (Windows).

Kein Import von pywebview im Hauptprozess: Fehlt es oder die WebView2-Laufzeit,
merkt das nur der Fenster-Prozess.
"""
