"""Startadapter über demselben Kern (Konzept 2.1, P16).

    paths.py          Datenordner je Startart (Desktop neben der EXE, Dienst unter %ProgramData%)
    core.py           CoreRunner: DB, App, Bindung je Stufe, Neubinden; von beiden Adaptern genutzt
    desktop.py        Desktop-Adapter: Tray + Browser; ist ein Dienst eingerichtet, nur Tray-Client
    winservice.py     Dienst-Adapter: Windows-Dienst (pywin32), ruft denselben CoreRunner
    service_admin.py  Einrichten/Entfernen/Starten/Stoppen des Dienstes (sc.exe, icacls, netsh)
    migrate.py        Umzug bestehender Daten in den Dienst-Datenordner und zurück
    uikey.py          Wie Tray und eigenes Fenster an ein Start-Token des laufenden Kerns kommen
    elevate.py        Windows-Hilfen: Admin-Prüfung, UAC-Neustart, Konsole des Aufrufers

Doku: docs/dienst.md.
"""
