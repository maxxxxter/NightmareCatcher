"""Pydantic-Modelle des API-Vertrags v2 (siehe docs/api-v2.md).

Diese Datei gehört der Basis. Pakete nutzen die Modelle als response_model und
füllen die Endpunkte; Änderungen am Vertrag bitte als "Änderungswunsch Basis"
im PR beschreiben. Felder dürfen ergänzt, aber nicht umbenannt oder entfernt werden.

Konventionen: Zeitstempel ts = Unix-Sekunden (float), Raten in Bit/s (*_bps),
Latenzen in ms (*_ms), Anteile in Prozent (*_pct / *_percent), Ampel `level`
= ok | warning | critical | unknown.
"""
from __future__ import annotations

import json
from typing import Any, Literal, Optional

from ncommon.categories import AGENT_CATEGORIES
from ncommon.hosts import is_valid_target
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Level = Literal["ok", "warning", "critical", "unknown"]
Severity = Literal["info", "warning", "critical"]
Range = Literal["5m", "1h", "24h", "7d", "30d"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --------------------------------------------------------------------------- allgemein

class NotImplementedOut(_Model):
    """Antwort (HTTP 501) für Endpunkte, die ein Paket noch nicht gefüllt hat."""
    status: Literal["not_implemented"] = "not_implemented"
    endpoint: str
    package: str = Field(description="Paket, das den Endpunkt füllt, z. B. P3")
    detail: str = "Dieser Endpunkt ist im API-Vertrag festgelegt, aber noch nicht umgesetzt."


class StatusOut(_Model):
    status: str = "ok"


class ResultOut(_Model):
    success: bool
    message: str


class UnifiTestPart(_Model):
    """Ergebnis eines Teiltests von POST /api/v2/admin/test/unifi."""
    success: bool
    message: str
    skipped: bool = Field(default=False, description="nicht geprüft, weil Zugangsdaten fehlen")


class UnifiTestOut(ResultOut):
    """Verbindungstest UniFi: alte API (Nutzer/Passwort) und Integration API (API-Key) getrennt.
    success = alle geprüften Teile erfolgreich und mindestens einer geprüft."""
    legacy: Optional[UnifiTestPart] = None
    integration: Optional[UnifiTestPart] = None


class EventOut(_Model):
    id: int
    ts: float
    source: str
    severity: Severity
    category: str
    device_name: Optional[str] = None
    floor: Optional[str] = None
    message: str
    detail: Optional[dict] = None


class EventWithRelatedOut(EventOut):
    related: list[dict] = []


# --------------------------------------------------------------------------- Ingest (Agent)

class MeasurementIn(_Model):
    target_label: str = Field(max_length=80)
    target_ip: str = Field(max_length=255)
    sent: int = Field(ge=0, le=10_000)
    received: int = Field(ge=0, le=10_000)
    avg_latency_ms: Optional[float] = None
    jitter_ms: Optional[float] = None


# Freie dict-Felder von Agenten: serialisiert höchstens so viele Zeichen.
MAX_DETAIL_CHARS = 4096


def _limit_json(v: Optional[dict], what: str) -> Optional[dict]:
    if v is not None and len(json.dumps(v, default=str)) > MAX_DETAIL_CHARS:
        raise ValueError(f"{what} zu groß (höchstens {MAX_DETAIL_CHARS} Zeichen als JSON)")
    return v


class EventIn(_Model):
    severity: Severity
    category: str
    message: str = Field(max_length=2000)
    detail: Optional[dict] = None

    @field_validator("detail")
    @classmethod
    def _detail_size(cls, v: Optional[dict]) -> Optional[dict]:
        return _limit_json(v, "detail")

    @field_validator("category")
    @classmethod
    def _agent_category(cls, v: str) -> str:
        if v not in AGENT_CATEGORIES:
            raise ValueError(f"Kategorie '{v}' darf ein Agent nicht melden (erlaubt: {', '.join(sorted(AGENT_CATEGORIES))})")
        return v


class ReportIn(_Model):
    """POST /api/report - abwärtskompatibel zu v1.x-Agenten; WLAN-Felder ab 2.0 optional."""
    device_name: str = Field(min_length=1, max_length=80)
    floor: str = Field(max_length=40)
    ts: float
    connection_type: Optional[str] = Field(default=None, max_length=20)
    wlan_signal_percent: Optional[int] = Field(default=None, ge=0, le=100)
    wlan_channel: Optional[int] = None
    rssi_dbm: Optional[int] = Field(default=None, ge=-120, le=0)
    band: Optional[str] = Field(default=None, max_length=10, description="2.4 | 5 | 6")
    bssid: Optional[str] = Field(default=None, max_length=17)
    tx_rate_mbps: Optional[float] = Field(default=None, ge=0)
    mac: Optional[str] = Field(default=None, max_length=17, description="MAC des Agent-PCs (Zuordnung zu clients)")
    agent_version: Optional[str] = Field(default=None, max_length=20)
    device_id: Optional[str] = Field(default=None, max_length=40,
                                     description="Feste Geräte-ID des PCs (ab 2.1, ncommon.measure.device_id)")
    measurements: list[MeasurementIn] = Field(default=[], max_length=50)
    events: list[EventIn] = Field(default=[], max_length=50)


class AgentCommand(_Model):
    id: int
    kind: str = Field(description="traceroute | measure_now")
    payload: dict = {}
    created_ts: float


class ReportOut(_Model):
    status: str = Field(default="ok", description="ok | duplicate (Server misst diesen PC selbst, nichts gespeichert)")
    commands: list[AgentCommand] = []


class AgentCommandsOut(_Model):
    commands: list[AgentCommand]


class TraceroutePayload(BaseModel):
    """Auftrag traceroute: Ziel optional (sonst wählt der Agent sein Internet-Ziel)."""
    model_config = ConfigDict(extra="forbid")
    target: Optional[str] = Field(default=None, max_length=253)
    trigger: Optional[Literal["mark", "anomaly", "manual"]] = None

    @field_validator("target")
    @classmethod
    def _target(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not is_valid_target(v):
            raise ValueError("Nur IP-Adresse oder Hostname erlaubt (nicht mit '-' beginnend)")
        return v


class MeasureNowPayload(BaseModel):
    """Auftrag measure_now: nur der Auslöser."""
    model_config = ConfigDict(extra="forbid")
    trigger: Optional[Literal["mark", "anomaly", "manual"]] = None


COMMAND_PAYLOADS = {"traceroute": TraceroutePayload, "measure_now": MeasureNowPayload}


class AgentCommandCreateIn(_Model):
    device_name: str = Field(min_length=1, max_length=80)
    kind: Literal["traceroute", "measure_now"]
    payload: dict = {}

    @model_validator(mode="after")
    def _check_payload(self):
        # Je Auftragsart nur bekannte Felder; ungültig -> 422.
        self.payload = COMMAND_PAYLOADS[self.kind].model_validate(self.payload).model_dump(exclude_none=True)
        return self


class AgentCommandCreateOut(_Model):
    id: int


class AgentCommandResultIn(_Model):
    device_name: str = Field(min_length=1, max_length=80)
    result: Optional[dict] = None

    @field_validator("result")
    @classmethod
    def _result_size(cls, v: Optional[dict]) -> Optional[dict]:
        return _limit_json(v, "result")


class TracerouteHop(_Model):
    hop: int = Field(ge=1, le=64)
    ip: Optional[str] = Field(default=None, max_length=64)
    host: Optional[str] = Field(default=None, max_length=255)
    rtt_ms: list[Optional[float]] = Field(default=[], max_length=10,
                                          description="je Versuch, None = Zeitüberschreitung")


class TracerouteIn(_Model):
    device_name: str = Field(min_length=1, max_length=80)
    target: str = Field(max_length=255)
    trigger: Literal["anomaly", "command", "manual"] = "anomaly"
    ts: Optional[float] = None
    hops: list[TracerouteHop] = Field(default=[], max_length=64)
    command_id: Optional[int] = None
    device_id: Optional[str] = Field(default=None, max_length=40)


class TracerouteOut(_Model):
    id: int
    ts: float
    device_name: str
    target: str
    trigger: str
    hops: list[TracerouteHop]


class TracerouteCreatedOut(_Model):
    id: int


# --------------------------------------------------------------------------- Übersicht (P3)

class Evidence(_Model):
    kind: str = Field(description="event | metric | traceroute | rule")
    text: str
    event_id: Optional[int] = None
    ts: Optional[float] = None
    value: Optional[float] = None
    unit: Optional[str] = None


class Diagnosis(_Model):
    level: Level
    text: str = Field(description="Ein Satz, z. B. 'Gerade alles in Ordnung' oder 'Wahrscheinlich: AP 1.OG ...'")
    cause_rule: Optional[str] = None
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    since_ts: Optional[float] = None
    affected: list[str] = []
    evidence: list[Evidence] = []
    incident_id: Optional[int] = None


class AreaHealth(_Model):
    area: Literal["agents", "lan", "wlan", "gateway", "internet"]
    label: str
    level: Level
    reason: Optional[str] = None


class IncidentSummary(_Model):
    id: int
    opened_ts: float
    closed_ts: Optional[float] = None
    status: Literal["open", "closed"]
    title: str
    cause_rule: Optional[str] = None
    confidence: Optional[float] = None
    scope: dict = {}
    event_count: int = 0
    level: Optional[Literal["ok", "warning", "critical"]] = Field(
        default=None, description="Ampel des Falls: geschlossen ok, offen warning/critical (Befund, kritische "
                                  "Ereignisse, Sicherheit)")


class FloorTile(_Model):
    floor: str
    level: Level
    devices: int = 0
    problems: int = 0
    reason: Optional[str] = None


class OverviewOut(_Model):
    ts: float
    diagnosis: Diagnosis
    areas: list[AreaHealth]
    open_incidents: list[IncidentSummary] = []
    floors: list[FloorTile] = []


# --------------------------------------------------------------------------- Störungen (P3)

class IncidentListOut(_Model):
    items: list[IncidentSummary]
    total: int


class IncidentDetailOut(IncidentSummary):
    diagnosis: Optional[Diagnosis] = None
    events: list[EventOut] = []
    traceroutes: list[TracerouteOut] = []


class MarkIn(_Model):
    note: str = Field(default="", max_length=200)
    device_name: Optional[str] = Field(default=None, max_length=80, description="Gerät, an dem es ruckelt")


class MarkOut(_Model):
    status: str = "ok"
    ts: float
    event_id: Optional[int] = None
    context_count: int = 0
    incident_id: Optional[int] = None
    commands: list[int] = Field(default=[], description="angestoßene Agent-Aufträge (Traceroute)")


# --------------------------------------------------------------------------- Geräte (P7)

class ClientSummary(_Model):
    mac: str
    name: Optional[str] = None
    ip: Optional[str] = None
    is_wired: Optional[bool] = None
    is_agent: bool = False
    ap_mac: Optional[str] = None
    ap_name: Optional[str] = None
    switch_mac: Optional[str] = None
    switch_name: Optional[str] = None
    switch_port: Optional[int] = None
    floor: Optional[str] = None
    first_seen: Optional[float] = None
    last_seen: Optional[float] = None
    is_known: bool = False
    rssi: Optional[int] = None
    band: Optional[str] = None
    latency_p95_ms: Optional[float] = None
    level: Level = "unknown"


class ClientListOut(_Model):
    items: list[ClientSummary]


class ClientSample(_Model):
    ts: float
    rssi: Optional[int] = None
    channel: Optional[int] = None
    band: Optional[str] = None
    bssid: Optional[str] = None
    tx_rate_mbps: Optional[float] = None
    source: str


class RoamEntry(_Model):
    ts: float
    from_ap: Optional[str] = None
    to_ap: Optional[str] = None


class LatencyBucket(_Model):
    le_ms: float = Field(description="obere Grenze des Balkens in ms")
    count: int


class LatencyDistributionOut(_Model):
    device: str
    target: Optional[str] = None
    range: Range
    count: int = 0
    p50_ms: Optional[float] = None
    p95_ms: Optional[float] = None
    p99_ms: Optional[float] = None
    max_ms: Optional[float] = None
    loss_percent: Optional[float] = None
    histogram: list[LatencyBucket] = []


class ClientDetailOut(_Model):
    client: ClientSummary
    range: Range
    samples: list[ClientSample] = []
    latency: list[LatencyDistributionOut] = []
    roams: list[RoamEntry] = []
    events: list[EventOut] = []


# --------------------------------------------------------------------------- Netz (P7, Basis für unifi/devices)

class UnifiDeviceOut(_Model):
    device_mac: str
    device_name: Optional[str] = None
    device_type: Optional[str] = None
    state: Optional[int] = None
    ts: float
    model: Optional[str] = None
    uptime: Optional[int] = None
    satisfaction: Optional[float] = None
    num_sta: Optional[int] = None
    floor: Optional[str] = None
    floor_source: Optional[str] = None
    ip: Optional[str] = None


class TopologyNode(_Model):
    id: str = Field(description="MAC oder agent:<name>")
    name: str
    type: Literal["gateway", "switch", "ap", "client", "agent", "unknown"]
    parent: Optional[str] = None
    port: Optional[int] = None
    floor: Optional[str] = None
    level: Level = "unknown"
    utilization_pct: Optional[float] = None
    detail: dict = {}


class TopologyOut(_Model):
    ts: float
    nodes: list[TopologyNode]


# --------------------------------------------------------------------------- Interner Durchsatz (P2)

class LanThroughputPoint(_Model):
    ts: float
    rx_bps: Optional[float] = None
    tx_bps: Optional[float] = None


class LanThroughputItem(_Model):
    device_mac: str
    device_name: Optional[str] = None
    device_type: Optional[str] = Field(default=None, description="usw | uap | ugw")
    floor: Optional[str] = None
    port_idx: Optional[int] = Field(default=None, description="None = Uplink des Geräts")
    port_name: Optional[str] = None
    is_uplink: bool = False
    link_mbps: Optional[float] = None
    rx_bps: Optional[float] = None
    tx_bps: Optional[float] = None
    utilization_pct: Optional[float] = None
    level: Level = "unknown"
    history: list[LanThroughputPoint] = Field(default=[], description="höchstens 120 Punkte")


class LanThroughputOut(_Model):
    ts: float
    source: Literal["legacy", "integration", "none"]
    items: list[LanThroughputItem]


# --------------------------------------------------------------------------- Muster (P3)

class HeatmapOut(_Model):
    days: int
    cells: list[list[int]] = Field(description="[Wochentag Mo=0][Stunde 0..23]")
    total: int
    max: int


class PatternItem(_Model):
    text: str = Field(description="z. B. 'jeden Abend 19–22 Uhr, 2,4 GHz, OG'")
    weekdays: list[int] = []
    hour_from: Optional[int] = None
    hour_to: Optional[int] = None
    floor: Optional[str] = None
    band: Optional[str] = None
    category: Optional[str] = None
    occurrences: int = 0
    confidence: Optional[float] = None


class PatternsOut(_Model):
    range: Range
    heatmap: HeatmapOut
    patterns: list[PatternItem] = []


# --------------------------------------------------------------------------- Brücke (P4)

class BridgeWebhookIn(BaseModel):
    """Webhook des Speed-Monitors: {title, message, wan, level, content, source}."""
    model_config = ConfigDict(extra="allow")
    title: Optional[str] = None
    message: Optional[str] = None
    wan: Optional[str] = None
    level: Optional[str] = None
    content: Optional[Any] = None
    source: Optional[str] = None


class HomeHealthIncident(_Model):
    id: int
    title: str
    opened_ts: float


class HomeHealthOut(_Model):
    """GET /api/v2/home-health - Ampel 'Heimnetz' für den Speed-Monitor."""
    level: Level
    label: str = "Heimnetz"
    text: str
    reasons: list[str] = []
    open_incidents: int = 0
    incidents: list[HomeHealthIncident] = []
    ts: float
    version: str


# --------------------------------------------------------------------------- Meta / Basis

class CategoryMeta(_Model):
    label: str
    area: str
    toggle: Optional[str] = None


class CategoriesOut(_Model):
    categories: dict[str, CategoryMeta]
    severities: dict[str, str]
    areas: dict[str, str]
    sources: dict[str, str]


class UiMetaOut(_Model):
    """GET /api/v2/meta/ui - offene Vorgaben für die Oberfläche (keine Geheimnisse)."""
    theme: str
    explicit: bool = Field(default=False, description="true = Farbschema ausdrücklich gesetzt (weicht von der "
                           "Empfehlung ab); false = Browser folgt dem Systemschema hell/dunkel")


class VersionOut(_Model):
    current: str
    latest: Optional[str] = None
    update_available: bool = False
    release_url: Optional[str] = None


class HealthSummaryOut(_Model):
    level: Level
    reasons: list[str]
    ts: float


class LoopStatus(_Model):
    name: str
    module: str
    running: bool
    paused: bool = False            # ruht wegen der Rolle dieser Instanz (P14)
    restarts: int
    last_error: Optional[str] = None
    last_error_ts: Optional[float] = None


class AdminStatusOut(_Model):
    password_set: bool
    local: bool
    agent_token_set: bool = False
    session: bool = False            # gültiges lokales Sitzungs-Token (P11)
    stage: str = "local"             # "local" | "server" (P11, core.capabilities)


class SettingsErrorOut(_Model):
    detail: str
    errors: dict[str, str]


# --------------------------------------------------------------------------- P12 Messung an diesem PC

class LocalTarget(_Model):
    label: str
    target: str


class LocalStatusOut(_Model):
    """GET /api/v2/local/status - Messung im Server-Prozess (Stufe 1 und 2)."""
    enabled: bool = Field(description="Einstellung local_measure_enabled")
    running: bool = Field(description="Messkern läuft gerade")
    device_id: str = Field(description="Feste Geräte-ID dieses PCs (nc1-…)")
    device_name: str
    floor: str = ""
    interval_seconds: int
    targets: list[LocalTarget] = []
    last_cycle_ts: Optional[float] = None
    connection_type: Optional[str] = None
    wlan: Optional[dict] = Field(default=None, description="WLAN-Werte des letzten Durchlaufs (wie im Agenten)")
    wlan_problem: Optional[str] = Field(default=None, description="location_permission | no_adapter")
    measurements: list[dict] = Field(default=[], description="je Ziel: label, ip, loss_percent, "
                                                             "avg_latency_ms, jitter_ms, level")
    events_last_cycle: int = 0
    traces_running: int = 0
    last_traceroute: Optional[dict] = None
    last_command: Optional[dict] = None
    log: list[str] = []
