"""Kopplung des Agenten mit dem Heimnetz-Server (Konzept 2.1 Regel 3, Paket P13).

1. Server finden: per mDNS (``_nightmarecatcher._tcp.local.``) oder über die
   eingegebene Adresse (``normalize_url``: „192.168.1.78“ wird zu
   ``http://192.168.1.78:8000``).
2. ``server_info``: prüft, dass unter der Adresse ein NightmareCatcher-Server
   mit eingeschaltetem Server-Modul antwortet.
3. ``claim``: löst den 6-stelligen Code ein, den der Server unter
   Einstellungen → Server-Modul → Agenten koppeln zeigt. Antwort: eigenes
   Agent-Token und die Vorgaben (Takt, Ziele, Schwellen).
4. ``fetch_config``: holt die Vorgaben später erneut (gekoppelter Agent).

``zeroconf`` ist optional: ohne die Bibliothek liefert ``discover`` eine leere
Liste und die Adresse muss eingegeben werden.
"""
from __future__ import annotations

import ipaddress
import threading
import time
from typing import Optional
from urllib.parse import urlsplit

import httpx

SERVICE_TYPE = "_nightmarecatcher._tcp.local."
DEFAULT_PORT = 8000
INFO_PATH = "/api/v2/pairing/info"
CLAIM_PATH = "/api/v2/pairing/claim"
CONFIG_PATH = "/api/v2/agent/config"
APP_ID = "NightmareCatcher"

CONFIG_KEYS = ("report_interval_seconds", "ping_count", "gateway", "internet",
               "loss_percent_trigger", "jitter_ms_trigger", "traceroute_on_anomaly")


class PairError(Exception):
    """Kopplung fehlgeschlagen; ``str(e)`` ist ein Text für den Nutzer."""


# --- Adresse --------------------------------------------------------------------

def normalize_url(text: str) -> str:
    """'192.168.1.78' -> 'http://192.168.1.78:8000'; Schema, Port und Pfad werden ergänzt bzw. entfernt."""
    raw = (text or "").strip()
    if not raw:
        raise PairError("Bitte die Adresse des Servers eingeben, z. B. 192.168.1.78.")
    if "://" not in raw:
        raw = f"http://{raw}"
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PairError("Die Adresse ist ungültig. Beispiel: 192.168.1.78 oder http://server:8000")
    host = parts.hostname
    try:
        port = parts.port or (DEFAULT_PORT if parts.scheme == "http" else 443)
    except ValueError:
        raise PairError("Der Port in der Adresse ist ungültig.") from None
    if ":" in host:          # IPv6
        host = f"[{host}]"
    return f"{parts.scheme}://{host}:{port}"


# --- Server finden (mDNS) -----------------------------------------------------------

def _service_entry(info) -> Optional[dict]:
    props = {}
    for k, v in (info.properties or {}).items():
        try:
            props[k.decode() if isinstance(k, bytes) else str(k)] = v.decode() if isinstance(v, bytes) else (v or "")
        except Exception:  # noqa: BLE001
            continue
    if props.get("app") and props.get("app") != APP_ID:
        return None
    addrs = []
    for raw in info.addresses or []:
        try:
            addrs.append(str(ipaddress.ip_address(raw)))
        except ValueError:
            continue
    v4 = [a for a in addrs if ":" not in a]
    if not v4 or not info.port:
        return None
    name = props.get("name") or info.name.split(".")[0]
    return {"name": name, "url": f"http://{v4[0]}:{info.port}", "addresses": v4,
            "version": props.get("version") or "", "port": info.port}


def discover(timeout: float = 3.0) -> list[dict]:
    """Sucht NightmareCatcher-Server im Heimnetz. Liste von
    {name, url, addresses, version, port}; leer ohne zeroconf oder ohne Fund."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except Exception:  # noqa: BLE001
        return []

    found: dict[str, dict] = {}
    lock = threading.Lock()

    class Listener(ServiceListener):
        def _add(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=1500)
            entry = _service_entry(info) if info else None
            if entry:
                with lock:
                    found[name] = entry

        add_service = _add
        update_service = _add

        def remove_service(self, zc, type_, name):
            with lock:
                found.pop(name, None)

    try:
        zc = Zeroconf()
    except Exception:  # noqa: BLE001 - z. B. kein Netz
        return []
    try:
        ServiceBrowser(zc, SERVICE_TYPE, Listener())
        time.sleep(max(0.5, timeout))
    finally:
        zc.close()
    with lock:
        return sorted(found.values(), key=lambda e: e["name"].lower())


# --- Gespräch mit dem Server -----------------------------------------------------------

def _detail(resp: httpx.Response) -> str:
    try:
        d = resp.json().get("detail")
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(d, dict):
        return str(d.get("message") or "")
    return str(d or "")


def server_info(client: httpx.Client, url: str) -> dict:
    """Prüft, dass unter ``url`` ein NightmareCatcher-Server mit Server-Modul antwortet."""
    try:
        resp = client.get(f"{url}{INFO_PATH}", timeout=5.0)
    except httpx.HTTPError as e:
        raise PairError(f"Server unter {url} nicht erreichbar ({type(e).__name__}). "
                        "Adresse prüfen und ob der Server läuft.") from None
    if resp.status_code in (403, 409):
        raise PairError("Der PC antwortet, aber das Server-Modul ist dort aus. Am Server unter "
                        "Einstellungen → Server-Modul „Dieses Gerät ist der Heimnetz-Server“ einschalten.")
    if resp.status_code in (404, 405, 501):
        raise PairError("Dieser Server kann noch nicht koppeln (älterer NightmareCatcher). "
                        "Server aktualisieren oder Adresse und Agent-Token von Hand eintragen.")
    if resp.status_code >= 400:
        raise PairError(f"Server meldet HTTP {resp.status_code}. {_detail(resp)}".strip())
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict) or data.get("app") != APP_ID:
        raise PairError("Unter dieser Adresse antwortet kein NightmareCatcher-Server.")
    return data


def claim(client: httpx.Client, url: str, code: str, device_name: str, device_id: Optional[str] = None,
          floor: Optional[str] = None, agent_version: Optional[str] = None) -> dict:
    """Löst den Kopplungscode ein. Liefert {agent_id, agent_token, server_name, version, config}."""
    digits = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(digits) != 6:
        raise PairError("Der Kopplungscode hat 6 Ziffern.")
    body = {"code": digits, "device_name": device_name, "device_id": device_id, "floor": floor or None,
            "agent_version": agent_version}
    try:
        resp = client.post(f"{url}{CLAIM_PATH}", json=body, timeout=10.0)
    except httpx.HTTPError as e:
        raise PairError(f"Server nicht erreichbar ({type(e).__name__}).") from None
    if resp.status_code == 429:
        raise PairError("Zu viele falsche Codes von diesem PC. Bitte einige Minuten warten.")
    if resp.status_code in (401, 410):
        raise PairError(_detail(resp) or "Der Kopplungscode stimmt nicht oder ist abgelaufen.")
    if resp.status_code == 409:
        raise PairError("Das Server-Modul ist am Server aus.")
    if resp.status_code >= 400:
        raise PairError(f"Kopplung abgelehnt (HTTP {resp.status_code}). {_detail(resp)}".strip())
    data = resp.json()
    if not isinstance(data, dict) or not data.get("agent_token"):
        raise PairError("Unerwartete Antwort des Servers.")
    data["config"] = clean_config(data.get("config"))
    return data


def clean_config(cfg) -> Optional[dict]:
    """Nur bekannte Schlüssel mit passendem Typ übernehmen (None, wenn nichts Brauchbares)."""
    if not isinstance(cfg, dict):
        return None
    out: dict = {}
    try:
        if "report_interval_seconds" in cfg:
            out["report_interval_seconds"] = max(5, min(300, int(cfg["report_interval_seconds"])))
        if "ping_count" in cfg:
            out["ping_count"] = max(3, min(30, int(cfg["ping_count"])))
        if cfg.get("gateway"):
            out["gateway"] = str(cfg["gateway"]).strip()[:255]
        if isinstance(cfg.get("internet"), list):
            out["internet"] = [str(x).strip()[:255] for x in cfg["internet"] if str(x).strip()][:5]
        for k in ("loss_percent_trigger", "jitter_ms_trigger"):
            if k in cfg:
                out[k] = float(cfg[k])
        if "traceroute_on_anomaly" in cfg:
            out["traceroute_on_anomaly"] = bool(cfg["traceroute_on_anomaly"])
    except (TypeError, ValueError):
        return None
    return out or None


def fetch_config(client: httpx.Client, url: str, token: str) -> Optional[dict]:
    """Aktuelle Vorgaben des Servers (None bei Fehler oder älterem Server)."""
    try:
        resp = client.get(f"{url}{CONFIG_PATH}", headers={"X-Agent-Token": token}, timeout=5.0)
    except httpx.HTTPError:
        return None
    if resp.status_code >= 400:
        return None
    try:
        return clean_config(resp.json())
    except Exception:  # noqa: BLE001
        return None

