# Mess-Bibliothek `ncommon.measure` (ab 2.1, Paket P12)

Ein Messkern für Agent und Server. Der Agent meldet per HTTP, der Server misst den
eigenen PC im selben Prozess und speichert direkt. Beide nutzen denselben Code für
Ping-Auswertung, WLAN-Telemetrie, Traceroute, Aufträge und Statusbild.

```
common/ncommon/measure/
  probe.py      Einzelmessung, Bewertung, Report-Aufbau (reine Funktionen)
  wlan.py       WLAN-Telemetrie (netsh, nur Windows)          (vorher agent/wlan_utils.py)
  tracer.py     Traceroute (tracert/traceroute) im Hop-Format  (vorher agent/tracer.py)
  device_id.py  feste Geräte-ID des PCs
  core.py       MeasureCore: Schleife, Traceroutes, Aufträge, Status (ohne Übertragung)
```

`agent/wlan_utils.py` und `agent/tracer.py` bleiben als Verweise bestehen
(`import wlan_utils` liefert dasselbe Modulobjekt wie `ncommon.measure.wlan`).

## Konfiguration

Ein `dict` in der Form, die der Agent seit 2.0 nutzt:

```python
{"agent":   {"device_name": "PC-Buero", "floor": "EG",
             "report_interval_seconds": 10, "ping_count": 8},
 "targets": {"gateway": "192.168.1.1", "floor_switch": "", "internet": ["1.1.1.1"]},
 "anomaly": {"loss_percent_trigger": 1.0, "jitter_ms_trigger": 10.0,
             "traceroute_on_anomaly": True}}
```

Der Agent ergänzt `agent.server_url` und `agent.agent_token`. Der Server baut das
`dict` aus seinen Einstellungen (`nc.collectors.local_measure.build_cfg`).

## `MeasureCore`

```python
MeasureCore(cfg, targets, log=print, on_status=None, trace_fn=None, wlan_fn=None,
            mac_fn=probe.local_mac, trace_workers=2, wlan_problem_fn=None,
            measure_fn=None, device_id=None)
```

Eine Unterklasse legt den Übertragungsweg fest:

| Methode | Rückgabe | Bedeutung |
|---|---|---|
| `submit_report(payload)` | `list[dict]` oder `None` | Report abliefern; Aufträge aus der Antwort, `None` = nicht abgeliefert |
| `submit_traceroute(payload)` | `(bool, int \| None)` | Traceroute abliefern; (abgeliefert, ID) |
| `post_result(command_id, result)` | `bool` | Ergebnis eines Auftrags melden |
| `fetch_commands()` | `list[dict]` | offene Aufträge zwischen zwei Reports (Standard: keine) |
| `can_poll()` | `bool` | darf `fetch_commands` jetzt laufen (Standard: ja) |

Aufträge haben die Form `{"id": int, "kind": "traceroute" | "measure_now", "payload": {...}}`
(siehe `docs/api-v2.md`, Abschnitt 4).

Ablauf und Aufrufe (alle thread-sicher):

- `cycle()` misst alle Ziele gleichzeitig (WLAN nebenher), liefert den Report über
  `submit_report` ab, startet bei Auffälligkeiten zu `Internet-*` eine Traceroute
  (höchstens eine je Ziel in 5 min), beantwortet gesammelte `measure_now`-Aufträge und
  nimmt neue Aufträge an. Gibt den Report zurück.
- `measure()` nur messen (ohne Abliefern): `(report, statuszeilen, wlan_problem)`.
- `run()` Schleife bis `stop()`; `wait_next(start, intervall)` wartet, ein
  `measure_now` oder `stop()` weckt vorzeitig, bei Intervallen über 10 s fragt sie alle
  5 s `fetch_commands` ab.
- `start_trace(ziel, auslöser, command_id=None)` Traceroute im Hintergrund
  (höchstens 8 gleichzeitig/wartend, je Ziel eine).
- `handle_command(cmd)` einzelnen Auftrag ausführen (doppelte IDs werden übersprungen).
- `snapshot()` Kopie des Statusbilds; `on_status` bekommt es nach jeder Änderung.
- `close(timeout=5)` nach `stop()`: wartende Traceroutes verfallen, laufende dürfen
  noch abliefern. Erst danach Übertragungsweg/Zwischenspeicher schließen.

Statusbild (Grundfelder): `running`, `device_name`, `floor`, `device_id`,
`last_cycle_ts`, `connection_type`, `wlan`, `wlan_problem`, `measurements` (je Ziel
`label`, `ip`, `loss_percent`, `avg_latency_ms`, `jitter_ms`, `level` ok|warning|critical),
`events_last_cycle`, `traces_running`, `last_traceroute`, `last_command`,
`commands_total`. Der Agent ergänzt `server`, `server_detail`, `server_since`,
`server_url`, `token_set`, `last_report_ts`, `outbox`.

## Report

Wie `ReportIn` in `docs/api-v2.md`; neu ab 2.1 das Feld `device_id`, wenn bekannt.
Traceroute-Meldungen tragen es ebenfalls.

## Feste Geräte-ID

`device_id.device_id()` liefert `nc1-` + 24 Hex-Zeichen, abgeleitet (SHA-256) aus der
maschinenweiten Kennung: Windows `MachineGuid` (HKLM, für alle Konten lesbar, also
auch für einen späteren Windows-Dienst), Linux `/etc/machine-id`, macOS
`IOPlatformUUID`. Die Kennung selbst verlässt den PC nicht. Ohne Kennung wird einmalig
eine Zufalls-ID unter `%ProgramData%\NightmareCatcher\device-id` bzw.
`~/.nightmarecatcher/device-id` abgelegt. `NC_DEVICE_ID` ersetzt die Kennung (geklonte
VMs, Tests).

Zweck: Läuft auf dem Server-PC zusätzlich ein separater Agent, haben beide dieselbe ID.
Solange die eigene Messung des Servers läuft, gilt sie; der Server antwortet dem Agenten
mit `status: "duplicate"` und speichert dessen Werte nicht. Aufträge an den Namen des
Agenten übernimmt dann die eigene Messung. Hängt die eigene Messung (kein Durchlauf seit
drei Intervallen, mindestens 60 s) oder ist sie ausgeschaltet, zählt der Agent wieder
normal. Nachgelieferte Meldungen aus der Zeit vor dem ersten eigenen Durchlauf zählen immer.

Die Messung im Server-Prozess läuft in einem eigenen Thread; beim Beenden wartet der
Loop auf ihn, ein gestoppter Messkern speichert nichts mehr.

## Für die Folgepakete

- **P13 Agent schlank / Kopplung:** `AgentCore` (agent/agent.py) ist schon eine
  Unterklasse; Kopplung ändert nur `server_url`/`agent_token` in der Konfiguration.
  Die `device_id` eignet sich als Schlüssel beim Koppeln.
- **P14 Rollenwechsel:** Wird ein Agent-PC zum Server, misst dort `local_measure`
  unter derselben `device_id` weiter; der alte Agent bekommt `duplicate`.
- **P15 Oberfläche:** `GET /api/v2/local/status` für eine Karte „Dieser PC“;
  Einstellungen Gruppe `local` („Messung an diesem PC“).
- **P16 Windows-Dienst:** Der Messkern läuft als Loop im Server-Prozess und braucht
  keine Anmeldung. WLAN-Werte über `netsh` sind unter einem Dienstkonto nicht
  garantiert (Ortungsfreigabe gilt je Benutzer): `wlan_problem` zeigt das an, die
  Ping-Messung läuft trotzdem. Das muss P16 auf echtem Windows prüfen.
