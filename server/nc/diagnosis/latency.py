"""Latenz-Verteilung p50/p95/p99 je Gerät und Ziel (F8).

Quelle sind die Agent-Messungen (measurements). Jede Messzeile ist der Mittelwert
eines Ping-Bündels des Agenten; die Perzentile beschreiben also die Verteilung der
Bündel-Mittelwerte, nicht einzelner Pakete. Für den Server selbst (device
"Server") werden die Einzel-Pings des Dauerpings (ping_history) genutzt.
"""
from __future__ import annotations

import math
import time
from typing import Optional

from nc.core import timerange
from nc.db import repo_measurements, repo_ping

BUCKETS_MS = [2, 5, 10, 20, 50, 100, 200, 500, 1000]
SERVER_DEVICES = {"server", "nightmarecatcher"}


def percentile(sorted_values: list[float], p: float) -> Optional[float]:
    """Perzentil mit linearer Interpolation (wie numpy 'linear')."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 1)
    k = (len(sorted_values) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    value = sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)
    return round(value, 1)


def histogram(values: list[float]) -> list[dict]:
    if not values:
        return []
    top = max(values)
    edges = [b for b in BUCKETS_MS if b < top] + [next((b for b in BUCKETS_MS if b >= top), math.ceil(top))]
    counts = [0] * len(edges)
    for v in values:
        for i, edge in enumerate(edges):
            if v <= edge:
                counts[i] += 1
                break
    return [{"le_ms": float(e), "count": c} for e, c in zip(edges, counts)]


def summarize(values: list[float], sent: int, received: int) -> dict:
    vals = sorted(v for v in values if v is not None)
    return {"count": len(vals), "p50_ms": percentile(vals, 50), "p95_ms": percentile(vals, 95),
            "p99_ms": percentile(vals, 99), "max_ms": round(vals[-1], 1) if vals else None,
            "loss_percent": round((1 - received / sent) * 100, 2) if sent else None,
            "histogram": histogram(vals)}


def distribution(device: str, target: Optional[str] = None, range_: str = timerange.DEFAULT_RANGE,
                 now: Optional[float] = None) -> dict:
    now = now or time.time()
    since_ts = timerange.since(range_, now)
    rows = repo_measurements.series(device, target or None, since_ts, now)
    if rows:
        values = [r["avg_latency_ms"] for r in rows if r["avg_latency_ms"] is not None and r["received_count"]]
        sent = sum(r["sent_count"] or 0 for r in rows)
        received = sum(r["received_count"] or 0 for r in rows)
        stats = summarize(values, sent, received)
    elif device.lower() in SERVER_DEVICES:
        raw = repo_ping.raw(target or "Internet", since_ts, now)
        values = [r["rtt_ms"] for r in raw if r["rtt_ms"] is not None]
        stats = summarize(values, len(raw), len(values))
    else:
        stats = summarize([], 0, 0)
    return {"device": device, "target": target or None, "range": range_ or timerange.DEFAULT_RANGE, **stats}


def per_target(device: str, range_: str = timerange.DEFAULT_RANGE, now: Optional[float] = None) -> list[dict]:
    """Verteilung je Ziel eines Geräts (für Geräte-Seite / P7)."""
    now = now or time.time()
    rows = repo_measurements.series(device, None, timerange.since(range_, now), now)
    targets = sorted({r["target_label"] for r in rows})
    return [distribution(device, t, range_, now) for t in targets]
