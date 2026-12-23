"""Tabelle ping_history: Dauerping/Wächter des Servers."""
from __future__ import annotations

from typing import Optional

from nc.db.conn import query, tx


def insert(ts: float, samples: dict[str, Optional[float]]) -> None:
    with tx() as c:
        c.executemany("INSERT INTO ping_history (ts, target, rtt_ms) VALUES (?, ?, ?)",
                      [(ts, target, rtt) for target, rtt in samples.items()])


def raw(target: str, since_ts: float, until_ts: Optional[float] = None) -> list[dict]:
    if until_ts is None:
        rows = query("SELECT ts, rtt_ms FROM ping_history WHERE target = ? AND ts >= ? ORDER BY ts ASC",
                     (target, since_ts))
    else:
        rows = query("SELECT ts, rtt_ms FROM ping_history WHERE target = ? AND ts >= ? AND ts <= ? "
                     "ORDER BY ts ASC", (target, since_ts, until_ts))
    return [dict(r) for r in rows]


def history(target: str, since_ts: float, max_points: int = 300) -> list[dict]:
    """Verlauf auf max_points heruntergerechnet (Mittel/Max je Bucket, Verlust = Anteil Timeouts)."""
    rows = raw(target, since_ts)
    if not rows:
        return []
    span = max(rows[-1]["ts"] - rows[0]["ts"], 1)
    bucket = span / max_points
    start = rows[0]["ts"]
    buckets: dict[int, list] = {}
    for r in rows:
        idx = min(int((r["ts"] - start) / bucket), max_points - 1)
        buckets.setdefault(idx, []).append(r["rtt_ms"])
    result = []
    for idx in sorted(buckets):
        vals = buckets[idx]
        ok = [v for v in vals if v is not None]
        result.append({
            "ts": round(start + idx * bucket),
            "avg_ms": round(sum(ok) / len(ok), 1) if ok else None,
            "max_ms": round(max(ok), 1) if ok else None,
            "loss_percent": round((len(vals) - len(ok)) / len(vals) * 100, 1),
        })
    return result


def prune(before_ts: float) -> None:
    with tx() as c:
        c.execute("DELETE FROM ping_history WHERE ts < ?", (before_ts,))
