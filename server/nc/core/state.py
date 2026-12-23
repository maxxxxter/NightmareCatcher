"""Gemeinsamer Laufzeitzustand (nur im Speicher), den Collectors schreiben und
Endpunkte lesen. Alles, was einen Neustart überleben muss, gehört in die DB."""
from __future__ import annotations

import threading
from collections import deque
from typing import Any, Optional


class RingBuffer:
    """Thread-sicherer Ringpuffer fester Länge."""

    def __init__(self, maxlen: int):
        self._dq: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def append(self, item: Any) -> None:
        with self._lock:
            self._dq.append(item)

    def items(self) -> list:
        with self._lock:
            return list(self._dq)

    def last(self) -> Optional[Any]:
        with self._lock:
            return self._dq[-1] if self._dq else None

    def __len__(self) -> int:
        return len(self._dq)

    def __bool__(self) -> bool:
        return bool(self._dq)


# Letzter Stand des Gateways: cpu, mem, temp, uptime, wan_latency_ms,
# wan_status, www_status, levels{cpu,mem,temp,wan_latency}
gateway_health: dict = {}

# Letzte Kennzahlen je UniFi-Gerät (MAC klein): channel_util_pct, ports_up,
# ports_total, cpu, mem (schreibt repo_unifi.upsert_device, liest der Netzplan)
device_stats: dict[str, dict] = {}

# Dauerping/Wächter je Ziel-Label: RingBuffer mit {"ts", "rtt"}
ping_samples: dict[str, RingBuffer] = {}

# Ergebnis des Update-Checks: tag, url, checked
latest_release: dict = {}


def ping_buffer(label: str, maxlen: int = 150) -> RingBuffer:
    buf = ping_samples.get(label)
    if buf is None:
        buf = ping_samples[label] = RingBuffer(maxlen)
    return buf


def reset() -> None:
    """Für Tests."""
    gateway_health.clear()
    device_stats.clear()
    ping_samples.clear()
    latest_release.clear()
