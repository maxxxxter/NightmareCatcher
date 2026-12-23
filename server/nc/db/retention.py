"""Aufbewahrungsfristen und zentrale Bereinigung (läuft stündlich)."""
from __future__ import annotations

import time
from typing import Optional

from nc.db import (repo_agent_commands, repo_clients, repo_events, repo_incidents, repo_lan_throughput,
                   repo_measurements, repo_notify_log, repo_ping, repo_topology, repo_traceroutes, repo_unifi,
                   repo_wan_context)
from nc.db.conn import tx

DAY = 86400
RETENTION = {
    "unifi_devices": 1 * DAY,
    "ping_history": 3 * DAY,
    "measurements": 14 * DAY,
    "client_samples": 14 * DAY,
    "clients_unknown": 90 * DAY,
    "events": 90 * DAY,
    "incidents": 180 * DAY,
    "traceroutes": 30 * DAY,
    "agent_commands": 7 * DAY,
    "wan_context": 30 * DAY,
    "topology_links": 7 * DAY,
    "notify_log": 90 * DAY,
    "speedtest_history": 90 * DAY,  # Alttabelle aus v1.x: wird nicht mehr beschrieben, läuft nur aus
    "lan_throughput": 3 * DAY,
    "lan_throughput_5m": 30 * DAY,
}


def prune(now: Optional[float] = None) -> None:
    now = now or time.time()
    r = RETENTION
    repo_unifi.prune(now - r["unifi_devices"])
    repo_ping.prune(now - r["ping_history"])
    repo_measurements.prune(now - r["measurements"])
    repo_clients.prune(now - r["client_samples"], now - r["clients_unknown"])
    repo_events.prune(now - r["events"])
    repo_incidents.prune(now - r["incidents"])
    repo_traceroutes.prune(now - r["traceroutes"])
    repo_agent_commands.prune(now - r["agent_commands"])
    repo_wan_context.prune(now - r["wan_context"])
    repo_topology.prune(now - r["topology_links"])
    repo_notify_log.prune(now - r["notify_log"])
    with tx() as c:
        c.execute("DELETE FROM speedtest_history WHERE ts < ?", (now - r["speedtest_history"],))
    repo_lan_throughput.prune(now - r["lan_throughput"], now - r["lan_throughput_5m"], now)
