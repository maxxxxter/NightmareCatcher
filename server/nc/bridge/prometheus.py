"""F9: Werte des Speed-Monitors über dessen Prometheus-Endpunkt abholen.

Der Speed-Monitor (udm-wan-speed-monitor) liefert unter
``http://<pc>:9877/metrics`` u. a.::

    udm_wan_download_bps, udm_wan_upload_bps, udm_wan_latency_ms, udm_wan_up,
    udm_wan_active, udm_wan_period_bytes, udm_internet_rtt_ms,
    udm_internet_jitter_ms, udm_internet_loss_percent

Ab Werk lauscht er nur auf 127.0.0.1; für einen anderen PC muss dort der
Schalter „Metriken im LAN“ an sein.

Der Loop ``bridge_prometheus`` liest alle ``bridge_poll_seconds`` und schreibt
einen Eintrag in ``wan_context`` mit ``source="speed_monitor"``. Ereignisse zu
WAN-Störungen erzeugt er bewusst nicht (das meldet der Speed-Monitor selbst per
Webhook, sonst gäbe es jede Störung doppelt). Nur wenn der Speed-Monitor
mehrfach hintereinander nicht erreichbar ist bzw. wieder erreichbar wird, gibt es
ein Hinweis-Ereignis (Kategorie ``system``).
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import threading
import time
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from nc.core.events import emit
from nc.core.registry import register_loop
from nc.db import repo_wan_context
from nc.settings import store as settings

log = logging.getLogger("nc.bridge.prometheus")

SOURCE = "speed_monitor"
MAX_BYTES = 1_000_000          # /metrics des Speed-Monitors ist wenige KB groß
TIMEOUT_S = 5.0
FAILS_BEFORE_EVENT = 3         # erst nach 3 Fehlversuchen in Folge melden
DISABLED_SLEEP_S = 10.0        # wie oft der abgeschaltete Loop die Einstellung prüft

METRICS = (
    "udm_wan_download_bps", "udm_wan_upload_bps", "udm_wan_latency_ms", "udm_wan_up",
    "udm_wan_active", "udm_wan_period_bytes", "udm_internet_rtt_ms",
    "udm_internet_jitter_ms", "udm_internet_loss_percent",
)

_LINE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)"
    r"(?:\{(?P<labels>.*)\})?"
    r"\s+(?P<value>\S+)"
    r"(?:\s+\S+)?\s*$"
)
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"((?:[^"\\]|\\.)*)"')


class BridgeError(Exception):
    """Abruf oder Auswertung fehlgeschlagen (Text ist für die Oberfläche gedacht)."""


# --------------------------------------------------------------------------- Zustand

_lock = threading.Lock()
_status: dict = {}


def _blank_status() -> dict:
    return {"last_ok_ts": None, "last_attempt_ts": None, "last_error": None,
            "consecutive_failures": 0, "wan": None, "values": None, "reported_down": False}


def reset() -> None:
    """Zustand leeren (Tests)."""
    with _lock:
        _status.clear()
        _status.update(_blank_status())


reset()


def status() -> dict:
    with _lock:
        return {k: v for k, v in _status.items() if k != "reported_down"}


# --------------------------------------------------------------------------- Parser

def _unescape(v: str) -> str:
    return v.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def parse_metrics(text: str, names: tuple[str, ...] = METRICS) -> list[tuple[str, dict, float]]:
    """Prometheus-Textformat lesen. Gibt (name, labels, wert) für die gesuchten Namen zurück.
    Kommentare, unbekannte Namen und nicht lesbare Zeilen werden übersprungen."""
    wanted = set(names)
    out: list[tuple[str, dict, float]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m or m.group("name") not in wanted:
            continue
        try:
            value = float(m.group("value"))
        except ValueError:
            continue
        if math.isnan(value) or math.isinf(value):
            continue
        labels = {k: _unescape(v) for k, v in _LABEL.findall(m.group("labels") or "")}
        out.append((m.group("name"), labels, value))
    return out


def _wan_of(labels: dict) -> Optional[str]:
    for key in ("wan", "interface", "name"):
        if labels.get(key):
            return labels[key]
    return None


def select_values(samples: list[tuple[str, dict, float]]) -> tuple[Optional[str], dict]:
    """Aus allen Proben die Werte der gerade aktiven WAN-Leitung herausziehen.

    Reihenfolge: WAN mit ``udm_wan_active == 1``, sonst erstes WAN mit
    ``udm_wan_up == 1``, sonst das erste gefundene. Internet-Werte (rtt, jitter,
    loss) werden von diesem WAN genommen, sonst ohne WAN-Label.
    """
    by_wan: dict[Optional[str], dict[str, float]] = {}
    order: list[Optional[str]] = []
    for name, labels, value in samples:
        wan = _wan_of(labels)
        if wan not in by_wan:
            by_wan[wan] = {}
            order.append(wan)
        by_wan[wan].setdefault(name, value)

    wan_keys = [w for w in order if any(k.startswith("udm_wan_") for k in by_wan[w])]
    chosen: Optional[str] = None
    for w in wan_keys:
        if by_wan[w].get("udm_wan_active") == 1:
            chosen = w
            break
    else:
        for w in wan_keys:
            if by_wan[w].get("udm_wan_up") == 1:
                chosen = w
                break
        else:
            chosen = wan_keys[0] if wan_keys else None

    vals = dict(by_wan.get(chosen, {}))
    for name in ("udm_internet_rtt_ms", "udm_internet_jitter_ms", "udm_internet_loss_percent"):
        if name not in vals and name in by_wan.get(None, {}):
            vals[name] = by_wan[None][name]
    return chosen, vals


def to_context(vals: dict) -> dict:
    """Prometheus-Werte auf die Spalten von wan_context abbilden."""
    up = vals.get("udm_wan_up")
    latency = vals.get("udm_wan_latency_ms")
    if latency is None:
        latency = vals.get("udm_internet_rtt_ms")
    return {
        "up": None if up is None else up >= 1,
        "latency_ms": latency,
        "down_bps": vals.get("udm_wan_download_bps"),
        "up_bps": vals.get("udm_wan_upload_bps"),
        "loss_percent": vals.get("udm_internet_loss_percent"),
        "jitter_ms": vals.get("udm_internet_jitter_ms"),
    }


# --------------------------------------------------------------------------- Abruf

def safe_url(url: str) -> str:
    """URL ohne Benutzer/Passwort (http://user:pw@host/... -> http://***@host/...) und ohne
    Query - so darf sie in Ereignisse und Logs."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(ungültige Adresse)"
    netloc = parts.netloc
    if "@" in netloc:
        netloc = "***@" + netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


async def fetch(url: str, client: Optional[httpx.AsyncClient] = None) -> str:
    """/metrics holen (Zeitlimit 5 s, höchstens 1 MB)."""
    if not url.lower().startswith(("http://", "https://")):
        raise BridgeError("Adresse muss mit http:// oder https:// beginnen")
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False)
    try:
        async with client.stream("GET", url, headers={"Accept": "text/plain"}) as r:
            if r.status_code != 200:
                raise BridgeError(f"Speed-Monitor antwortet mit HTTP {r.status_code}")
            chunks, size = [], 0
            async for chunk in r.aiter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise BridgeError("Antwort zu groß (mehr als 1 MB)")
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace")
    except httpx.TimeoutException as e:
        raise BridgeError("Zeitüberschreitung beim Abruf") from e
    except httpx.HTTPError as e:
        raise BridgeError(f"Nicht erreichbar ({type(e).__name__})") from e
    finally:
        if own:
            await client.aclose()


async def read_once(url: str, client: Optional[httpx.AsyncClient] = None) -> tuple[Optional[str], dict]:
    """Einmal abrufen und auswerten: (wan, Spalten für wan_context)."""
    text = await fetch(url, client)
    samples = parse_metrics(text)
    if not samples:
        raise BridgeError("Keine udm_*-Metriken gefunden - ist das der Speed-Monitor?")
    wan, vals = select_values(samples)
    return wan, to_context(vals)


async def poll_once(url: str, client: Optional[httpx.AsyncClient] = None) -> bool:
    """Ein Durchlauf des Loops: abrufen, speichern, Zustand und Hinweis-Ereignisse pflegen."""
    now = time.time()
    try:
        wan, ctx = await read_once(url, client)
    except BridgeError as e:
        with _lock:
            _status["last_attempt_ts"] = now
            _status["last_error"] = str(e)
            _status["consecutive_failures"] += 1
            fire = (_status["consecutive_failures"] >= FAILS_BEFORE_EVENT and not _status["reported_down"])
            if fire:
                _status["reported_down"] = True
        log.info("Speed-Monitor nicht abrufbar: %s", e)
        if fire:
            await asyncio.to_thread(
                emit, "bridge", "info", "system",
                f"Speed-Monitor nicht erreichbar ({e}). Internet-Kontext kommt jetzt vom Gateway.",
                detail={"url": safe_url(url), "error": str(e)})
        return False

    await asyncio.to_thread(repo_wan_context.insert, SOURCE, ts=now, **ctx)
    with _lock:
        recovered = _status["reported_down"]
        _status.update(last_ok_ts=now, last_attempt_ts=now, last_error=None, consecutive_failures=0,
                       wan=wan, values=ctx, reported_down=False)
    if recovered:
        await asyncio.to_thread(emit, "bridge", "info", "system", "Speed-Monitor wieder erreichbar.",
                                detail={"url": safe_url(url)})
    return True


@register_loop("bridge_prometheus")
async def poll_prometheus() -> None:
    async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:
        while True:
            enabled = settings.get("bridge_enabled")
            url = (settings.get("bridge_prom_url") or "").strip()
            if not (enabled and url):
                await asyncio.sleep(DISABLED_SLEEP_S)
                continue
            await poll_once(url, client)
            await asyncio.sleep(max(10, int(settings.get("bridge_poll_seconds") or 30)))
