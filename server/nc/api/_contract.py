"""Platzhalter (HTTP 501) für Endpunkte des API-Vertrags, die ein Paket noch füllt.

app.py hängt einen Platzhalter nur an, wenn kein Paket-Router denselben Pfad
(mit gleicher Methode) schon bereitstellt. Pakete legen ihre Endpunkte also
einfach in ihrer eigenen Datei an - diese Liste muss dafür nicht geändert werden.
"""
from __future__ import annotations

from nc.api import models as m

# (Methode, Pfad, Paket, Antwortmodell bei Erfolg, Zusammenfassung)
CONTRACT: list[tuple[str, str, str, type, str]] = [
    ("GET", "/api/v2/overview", "P3", m.OverviewOut, "Diagnose-Satz, Bereichs-Ampeln, offene Störungen, Etagen"),
    ("GET", "/api/v2/incidents", "P3", m.IncidentListOut, "Störungsfälle (?range=&status=open|closed)"),
    ("GET", "/api/v2/incidents/{incident_id}", "P3", m.IncidentDetailOut, "Störungsfall mit Belegen und Ereignissen"),
    ("POST", "/api/v2/mark", "P3", m.MarkOut, "Marker 'Jetzt ruckelt es' mit Analyse-Schnappschuss"),
    ("GET", "/api/v2/patterns", "P3", m.PatternsOut, "Heatmap und Wiederkehr-Muster (?range=)"),
    ("GET", "/api/v2/latency/distribution", "P3", m.LatencyDistributionOut,
     "Latenz-Verteilung p50/p95/p99 (?device=&target=&range=)"),
    ("GET", "/api/v2/clients", "P7", m.ClientListOut, "Endgeräte mit Zustand"),
    ("GET", "/api/v2/clients/{mac}", "P7", m.ClientDetailOut, "Endgerät im Detail (?range=)"),
    ("GET", "/api/v2/topology", "P7", m.TopologyOut, "Netzplan Gateway → Switches → APs → Clients"),
    ("GET", "/api/v2/lan/throughput", "P2", m.LanThroughputOut, "Interner Durchsatz (?range=&scope=uplinks|all)"),
    ("GET", "/api/v2/lan/throughput/{device_mac}", "P2", m.LanThroughputOut,
     "Interner Durchsatz aller aktiven Ports eines Geräts (?range=)"),
    ("POST", "/api/v2/bridge/webhook", "P4", m.StatusOut, "Webhook des Speed-Monitors (Token)"),
    ("GET", "/api/v2/home-health", "P4", m.HomeHealthOut, "Ampel 'Heimnetz' für den Speed-Monitor"),
]
