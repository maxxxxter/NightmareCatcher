"""NightmareCatcher-Server 2.0.

Aufbau (siehe docs/architektur.md):
    core/        Registrierung, Ereignisse, Bewertung, Laufzeitzustand, Zugangsschutz
    db/          Verbindung, versionierte Migrationen, ein Repo je Tabelle
    settings/    Schema aller Einstellungen (Typ, Default, Gruppe) und Speicher
    api/         HTTP-Endpunkte; je Paket eine eigene Datei
    collectors/  Hintergrund-Abfragen (UniFi, Dauerping)
    unifi/       UniFi-Client
    diagnosis/   Diagnose-Engine (P3)
    bridge/      Brücke zum Speed-Monitor (P4)
    notify/      Benachrichtigungen (P5)
"""
import sys
from pathlib import Path

# common/ncommon liegt neben server/; beim Start aus dem Quellcode einhängen.
_common = Path(__file__).resolve().parent.parent.parent / "common"
if _common.is_dir() and str(_common) not in sys.path:
    sys.path.insert(0, str(_common))
