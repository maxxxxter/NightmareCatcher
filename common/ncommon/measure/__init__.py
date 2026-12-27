"""Gemeinsame Mess-Bibliothek von Agent und Server (ab 2.1).

Module:

- ``probe``     Einzelmessung je Ziel (Ping, Jitter, Verlust), Bewertung, Report-Aufbau.
- ``wlan``      WLAN-Telemetrie des eigenen PCs (``netsh wlan show interfaces``, nur Windows).
- ``tracer``    Traceroute (``tracert``/``traceroute``) im Hop-Format des API-Vertrags.
- ``device_id`` feste Geräte-ID des PCs (``nc1-`` + 24 Hex), Schutz vor Doppelmeldungen.
- ``core``      ``MeasureCore``: Mess-Schleife, Traceroutes, Aufträge, Statusbild,
                ohne Übertragungsweg. Der Agent (HTTP + Zwischenspeicher) und die
                Messung im Server-Prozess (direkt in die Datenbank) sind Unterklassen.

Vertrag: siehe ``core.MeasureCore`` und docs/mess-bibliothek.md.
Die Untermodule werden einzeln importiert (``from ncommon.measure import probe``),
damit ein Import nichts Unnötiges lädt.
"""

CONTRACT_VERSION = 1
