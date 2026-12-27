"""Welche Tabellen beim Rollenwechsel hochgeladen werden und wie der Server sie
übernimmt (P14, Konzept 2.1 Regel 2).

Arten der Übernahme (``mode``):

- ``merge``    Bestand (Geräte, Clients, Etagen, Netzplan): fehlende Einträge kommen
               dazu, vorhandene behält der Server (Clients: frühestes ``first_seen``,
               spätestes ``last_seen``, „bekannt“ bleibt bekannt).
- ``dedupe``   Messreihen eines Geräts (Messungen, Traceroutes, Ereignisse,
               Störungsfälle): übernommen, außer der Server hat genau diesen Eintrag
               schon (gleicher Schlüssel, z. B. Zeitpunkt + Gerät + Ziel). Störungsfälle
               werden zusätzlich über Quell-PC + Quell-ID wiedererkannt
               (``history_import_ids``), weil sich ihr Titel ändert.
- ``gapfill``  Zeitreihen, die jeder NightmareCatcher selbst aus UniFi oder dem
               Dauerping erzeugt: nur die Zeit **vor** dem ersten eigenen Wert des
               Servers (Grenze je Tabelle, ermittelt vor dem ersten Import, gilt für
               alle Quell-PCs) und nicht in einem Zeitraum, den schon ein anderer
               Quell-PC gefüllt hat. So entsteht keine doppelte Kurve für denselben
               Zeitraum. Eine schon vorhandene gleiche Zeile (Schlüssel) wird
               übersprungen. WLAN-Werte, die ein PC selbst gemessen hat
               (``client_samples`` mit Quelle ``agent``), sind keine solche Kurve:
               sie werden nur per Schlüssel entdoppelt (``gapfill_scope``).

Alle Arten sind ohne die rowid-Marke wiederholbar (Schlüssel bzw. Merge); die Marke
spart nur Arbeit. Bestand und Störungsfälle werden deshalb bei jedem Versuch ganz geschickt (klein; neue
Ereignis-Verknüpfungen eines schon übernommenen Falls kommen so nach), und
werden rowids nach dem Leeren einer Tabelle neu vergeben, beginnt der Upload dieser
Tabelle wieder bei 0 (``restart``).

Nicht hochgeladen werden Einstellungen (enthalten Zugangsdaten und gehören zum
jeweiligen PC), Agent-Aufträge, das Benachrichtigungs-Protokoll und die alte
Speedtest-Tabelle.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableSpec:
    name: str
    mode: str                         # merge | dedupe | gapfill
    columns: tuple[str, ...]          # übertragene Spalten (ohne rowid/id)
    key: tuple[str, ...] = ()         # merge: Primärschlüssel; dedupe/gapfill: Vergleichsschlüssel
    ts_column: str = "ts"             # Zeitspalte (gapfill-Grenze, Erkennung wiederverwendeter rowids)
    # gapfill nur für Zeilen mit dieser Spalte = Wert (z. B. UniFi-Werte); übrige Zeilen
    # dieser Tabelle (eigene Messwerte des PCs) werden nur per Schlüssel entdoppelt.
    gapfill_scope: tuple[str, str] | None = None

    @property
    def always_full(self) -> bool:
        """Bei jedem Upload ganz schicken (ohne rowid-Marke): Bestand und Störungsfälle,
        deren Ereignis-Verknüpfungen sich nach einem früheren Upload noch ändern können
        (z. B. nach einer Zeit mit eigener Auswertung). Klein und wiederholbar."""
        return self.mode == "merge" or self.name == "incidents"

    @property
    def order_ts(self) -> str:
        return "opened_ts" if self.name == "incidents" else self.ts_column


# Reihenfolge = Upload-Reihenfolge: Bestand zuerst, Traceroutes und Störungsfälle vor den
# Ereignissen (die auf sie verweisen und ihre Fall-Verknüpfungen mitbringen), große
# Zeitreihen zuletzt.
TABLES: tuple[TableSpec, ...] = (
    TableSpec("unifi_devices", "merge",
              ("device_mac", "ts", "device_name", "device_type", "state", "model", "uptime", "satisfaction",
               "num_sta", "ip"), key=("device_mac",)),
    TableSpec("device_floor_map", "merge", ("device_mac", "floor", "source"), key=("device_mac",)),
    TableSpec("clients", "merge",
              ("mac", "name", "ip", "is_wired", "ap_mac", "switch_mac", "switch_port", "first_seen", "last_seen",
               "is_known"), key=("mac",)),
    TableSpec("topology_links", "merge", ("child_mac", "parent_mac", "port", "ts"), key=("child_mac",)),
    TableSpec("traceroutes", "dedupe", ("ts", "device_name", "target", "trigger", "hops_json"),
              key=("ts", "device_name", "target")),
    TableSpec("incidents", "dedupe",
              ("opened_ts", "closed_ts", "status", "title", "cause_rule", "confidence", "scope_json"),
              key=("opened_ts", "title")),
    TableSpec("events", "dedupe",
              ("ts", "source", "severity", "category", "device_name", "floor", "message", "detail_json"),
              key=("ts", "source", "category", "message", "device_name")),
    TableSpec("measurements", "dedupe",
              ("ts", "device_name", "floor", "target_label", "target_ip", "sent_count", "received_count",
               "loss_percent", "avg_latency_ms", "jitter_ms", "connection_type", "wlan_signal_percent",
               "wlan_channel", "rssi_dbm", "band", "bssid", "tx_rate_mbps"),
              key=("ts", "device_name", "target_label")),
    TableSpec("client_samples", "gapfill",
              ("ts", "mac", "rssi", "channel", "band", "bssid", "tx_rate_mbps", "source"), key=("mac", "ts", "source"),
              gapfill_scope=("source", "unifi")),
    TableSpec("wan_context", "gapfill",
              ("ts", "source", "up", "latency_ms", "down_bps", "up_bps", "loss_percent", "jitter_ms"),
              key=("ts", "source")),
    TableSpec("ping_history", "gapfill", ("ts", "target", "rtt_ms"), key=("target", "ts")),
    TableSpec("lan_throughput_5m", "gapfill",
              ("ts", "device_mac", "port_idx", "rx_avg_bps", "tx_avg_bps", "rx_max_bps", "tx_max_bps", "link_mbps"),
              key=("device_mac", "port_idx", "ts")),
    TableSpec("lan_throughput", "gapfill", ("ts", "device_mac", "port_idx", "rx_bps", "tx_bps", "link_mbps"),
              key=("device_mac", "port_idx", "ts")),
)
BY_NAME: dict[str, TableSpec] = {t.name: t for t in TABLES}

# Pflichtspalten (NOT NULL ohne Default im Schema): fehlen sie, wird die Zeile übersprungen.
REQUIRED: dict[str, tuple[str, ...]] = {
    "unifi_devices": ("device_mac", "ts"),
    "device_floor_map": ("device_mac", "floor"),
    "clients": ("mac", "first_seen", "last_seen"),
    "topology_links": ("child_mac", "ts"),
    "events": ("ts", "source", "severity", "category", "message"),
    "incidents": ("opened_ts", "title"),
    "measurements": ("ts", "device_name", "floor", "target_label", "target_ip", "sent_count", "received_count",
                     "loss_percent"),
    "traceroutes": ("ts", "device_name", "target", "trigger", "hops_json"),
    "client_samples": ("ts", "mac", "source"),
    "wan_context": ("ts", "source"),
    "ping_history": ("ts", "target"),
    "lan_throughput_5m": ("ts", "device_mac"),
    "lan_throughput": ("ts", "device_mac"),
}

# Je Stapel höchstens so viele Zeilen (Server lehnt mehr ab) ...
MAX_BATCH_ROWS = 500
# ... und höchstens so viele Bytes JSON (UTF-8, ohne Hülle; Grenze des Servers: 512 KB je
# Anfrage, die Hülle mit Quelle und Tabelle ist klein).
TARGET_BATCH_BYTES = 300 * 1024
