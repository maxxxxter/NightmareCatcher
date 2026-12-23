"""Heatmap und Wiederkehr-Muster (F8), z. B. 'jeden Abend 19–22 Uhr, 2,4 GHz, 1.OG'.

Grundlage sind Warnungen und kritische Ereignisse plus Nutzer-Marker im
Zeitraum. Ein Muster ist ein zusammenhängendes Stundenfenster, in dem an
genügend verschiedenen Tagen Probleme auftraten, wahlweise eingegrenzt auf
Etage und Funkband. Zeiten sind Ortszeit des Servers. Ein Fenster über
Mitternacht (z. B. 22–2 Uhr) ist ein Muster mit hour_from > hour_to.
"""
from __future__ import annotations

import math
import time
from collections import Counter
from typing import Optional

from nc.core import timerange
from nc.db import repo_events, repo_measurements
from nc.diagnosis.rules import BAND_FROM_RADIO
from nc.diagnosis.snapshot import DERIVED_CATEGORIES

MIN_SPAN_DAYS = 3          # kürzere Zeiträume ergeben keine belastbaren Muster
MIN_DAYS = 3               # ein Muster braucht mindestens so viele verschiedene Tage
SHARE_OF_DAYS = 0.35       # ... und mindestens diesen Anteil der beobachteten Tage
MAX_PATTERNS = 6
WEEKDAY_SHORT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
HEAT_EXCLUDE = DERIVED_CATEGORIES - {"user_marker"}


def _relevant(e: dict) -> bool:
    if e["category"] == "user_marker":
        return True
    return e["severity"] in ("warning", "critical") and e["category"] not in HEAT_EXCLUDE


def _events(since_ts: float, now: float) -> list[dict]:
    rows = repo_events.search(since_ts, until_ts=now, limit=100000)
    return [e for e in reversed(rows) if _relevant(e)]


def heatmap(events: list[dict], days: int) -> dict:
    cells = [[0] * 24 for _ in range(7)]
    for e in events:
        lt = time.localtime(e["ts"])
        cells[lt.tm_wday][lt.tm_hour] += 1
    return {"days": days, "cells": cells, "total": len(events),
            "max": max((v for row in cells for v in row), default=0)}


def _band_of(e: dict, device_band: dict[str, str]) -> Optional[str]:
    d = e.get("detail") or {}
    band = d.get("band") or BAND_FROM_RADIO.get(str(d.get("radio") or "").lower())
    if band:
        return str(band)
    if e["category"] in ("wifi_signal", "packet_loss", "jitter", "disconnect", "wifi_roaming"):
        return device_band.get(e["device_name"] or "")
    return None


def _daypart(hour: int) -> tuple[str, str]:
    """(Substantiv für 'jeden …', Adverb)"""
    if 5 <= hour < 11:
        return "jeden Morgen", "morgens"
    if 11 <= hour < 14:
        return "jeden Mittag", "mittags"
    if 14 <= hour < 18:
        return "jeden Nachmittag", "nachmittags"
    if 18 <= hour < 23:
        return "jeden Abend", "abends"
    return "jede Nacht", "nachts"


def _weekday_text(weekdays: set[int], hour: int) -> str:
    every, adverb = _daypart(hour)
    if len(weekdays) >= 6:
        return every
    if weekdays <= {0, 1, 2, 3, 4} and len(weekdays) >= 3:
        return f"werktags {adverb}"
    if weekdays <= {5, 6}:
        return f"am Wochenende {adverb}"
    return f"{', '.join(WEEKDAY_SHORT[d] for d in sorted(weekdays))} {adverb}"


def _windows(hour_dates: dict[int, set[str]], need: int) -> list[tuple[int, int]]:
    """Zusammenhängende Stundenfenster [von, bis), in denen jede Stunde an >= need Tagen auffiel."""
    out, start = [], None
    for h in range(25):
        ok = h < 24 and len(hour_dates.get(h, ())) >= need
        if ok and start is None:
            start = h
        elif not ok and start is not None:
            out.append((start, h))
            start = None
    # Über Mitternacht: 22–24 und 0–2 sind ein Fenster 22–2 (von > bis).
    if len(out) >= 2 and out[0][0] == 0 and out[-1][1] == 24:
        out = [(out[-1][0], out[0][1])] + out[1:-1]
    return out


def _in_window(hour: int, h_from: int, h_to: int) -> bool:
    if h_from < h_to:
        return h_from <= hour < h_to
    return hour >= h_from or hour < h_to            # über Mitternacht


def _hours(h_from: int, h_to: int) -> set[int]:
    return {h for h in range(24) if _in_window(h, h_from, h_to)}


def find_patterns(events: list[dict], span_days: int, device_band: Optional[dict] = None) -> list[dict]:
    device_band = device_band or {}
    if span_days < MIN_SPAN_DAYS or not events:
        return []
    need = max(MIN_DAYS, math.ceil(SHARE_OF_DAYS * span_days))
    enriched = []
    for e in events:
        lt = time.localtime(e["ts"])
        enriched.append({"e": e, "hour": lt.tm_hour, "wday": lt.tm_wday, "date": time.strftime("%Y-%m-%d", lt),
                         "night": time.strftime("%Y-%m-%d", time.localtime(e["ts"] - (lt.tm_hour + 1) * 3600)),
                         "floor": e.get("floor"), "band": _band_of(e, device_band)})
    groups: dict[tuple, list[dict]] = {(None, None): enriched}
    for x in enriched:
        if x["floor"]:
            groups.setdefault((x["floor"], None), []).append(x)
        if x["band"]:
            groups.setdefault((None, x["band"]), []).append(x)
        if x["floor"] and x["band"]:
            groups.setdefault((x["floor"], x["band"]), []).append(x)

    candidates = []
    for (floor, band), items in groups.items():
        hour_dates: dict[int, set[str]] = {}
        for x in items:
            hour_dates.setdefault(x["hour"], set()).add(x["date"])
        for h_from, h_to in _windows(hour_dates, need):
            inside = [x for x in items if _in_window(x["hour"], h_from, h_to)]
            wraps = h_from > h_to
            # Über Mitternacht zählt eine Nacht einmal: Ereignisse nach 0 Uhr gehören zum Vortag.
            dates = {x["night"] if wraps and x["hour"] < h_to else x["date"] for x in inside}
            weekdays = {(x["wday"] - 1) % 7 if wraps and x["hour"] < h_to else x["wday"] for x in inside}
            category = Counter(x["e"]["category"] for x in inside).most_common(1)[0][0]
            when = _weekday_text(weekdays, 23 if wraps else h_from)
            parts = [f"{when} {h_from}–{h_to} Uhr"]
            if band:
                parts.append(f"{band.replace('.', ',')} GHz")
            if floor:
                parts.append(floor)
            candidates.append({
                "text": ", ".join(parts), "weekdays": sorted(weekdays), "hour_from": h_from, "hour_to": h_to,
                "floor": floor, "band": band, "category": category, "occurrences": len(dates),
                "confidence": round(min(0.95, len(dates) / span_days), 2),
                "_specific": int(floor is not None) + int(band is not None), "_events": len(inside),
            })

    # Allgemeine Muster weglassen, wenn ein spezifischeres fast dasselbe erklärt.
    result = []
    for c in sorted(candidates, key=lambda c: (-c["_specific"], -c["occurrences"], -c["_events"])):
        covered = any(
            r["_specific"] > c["_specific"] and _hours(r["hour_from"], r["hour_to"]) & _hours(c["hour_from"], c["hour_to"])
            and (c["floor"] in (None, r["floor"])) and (c["band"] in (None, r["band"]))
            and r["_events"] >= 0.8 * c["_events"]
            for r in result)
        if not covered:
            result.append(c)
    result.sort(key=lambda c: (-c["confidence"], -c["_specific"], c["hour_from"]))
    return [{k: v for k, v in c.items() if not k.startswith("_")} for c in result[:MAX_PATTERNS]]


def patterns(range_: str = "7d", now: Optional[float] = None) -> dict:
    now = now or time.time()
    seconds = timerange.seconds(range_)
    since_ts = now - seconds
    events = _events(since_ts, now)
    days = max(1, round(seconds / 86400))
    span = days
    if events:
        span = min(days, max(1, math.ceil((now - events[0]["ts"]) / 86400)))
    device_band = {r["device_name"]: r["band"] for r in repo_measurements.latest_per_device_target() if r["band"]}
    return {"range": range_, "heatmap": heatmap(events, days), "patterns": find_patterns(events, span, device_band)}
