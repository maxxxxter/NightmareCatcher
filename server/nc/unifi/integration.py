"""Client für die offizielle UniFi Network Integration API (API-Key, Header ``X-API-KEY``).

Basis-Pfad auf UniFi-OS-Konsolen: ``/proxy/network/integration/v1``, auf dem
klassischen Controller ``/integration/v1``. Welcher passt, wird beim ersten Abruf
erkannt.

**[ANNAHME, am echten Controller prüfen]** Die Feldnamen der Antworten
(``macAddress``, ``state``, ``uplink.txRateBps`` …) stammen aus der öffentlichen
Beschreibung der API, die Schemata waren bei der Recherche nicht vollständig
einsehbar. Der Code liest deshalb defensiv (mehrere Schreibweisen, fehlende
Felder sind kein Fehler), siehe ``nc/unifi/normalize.py``.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx

log = logging.getLogger("nc.unifi.integration")

BASE_CANDIDATES = ("/proxy/network/integration/v1", "/integration/v1")
PAGE_LIMIT = 200
MAX_PAGES = 25


class IntegrationError(Exception):
    """Integration API nicht nutzbar (Key abgelehnt, nicht erreichbar, nicht vorhanden)."""


def _items(data: Any) -> list[dict]:
    """Liste aus einer Antwort: ``{"data": [...]}`` oder direkt ``[...]``."""
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    if isinstance(data, dict):
        for key in ("data", "items", "results"):
            if isinstance(data.get(key), list):
                return [d for d in data[key] if isinstance(d, dict)]
    return []


class IntegrationClient:
    def __init__(self, controller_url: str, api_key: str, site: str = "default",
                 verify_ssl: bool = False, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.base = controller_url.rstrip("/")
        self.api_key = api_key
        self.site = site or "default"
        self._client = httpx.AsyncClient(verify=verify_ssl, timeout=10.0, transport=transport,
                                         headers={"X-API-KEY": api_key, "Accept": "application/json"})
        self._prefix: Optional[str] = None
        self._site_id: Optional[str] = None
        self._stats_suffix: Optional[str] = None
        self._blocked_until = 0.0
        self.last_error = ""

    def _block(self, reason: str, seconds: float) -> None:
        self._blocked_until = time.time() + seconds
        self.last_error = reason
        log.warning("UniFi Integration API: %s - nächster Versuch in %d s", reason, int(seconds))

    async def _raw_get(self, url: str, params: Optional[dict] = None) -> httpx.Response:
        try:
            return await self._client.get(url, params=params)
        except httpx.HTTPError as e:
            self._block(f"Controller nicht erreichbar: {e}", 30)
            raise IntegrationError(self.last_error) from e

    async def _detect_prefix(self) -> str:
        if self._prefix:
            return self._prefix
        for cand in BASE_CANDIDATES:
            resp = await self._raw_get(f"{self.base}{cand}/sites", {"limit": 1})
            if resp.status_code == 200:
                self._prefix = cand
                return cand
            if resp.status_code in (401, 403):
                self._block(f"API-Key abgelehnt (HTTP {resp.status_code}). Key in den Einstellungen prüfen", 900)
                raise IntegrationError(self.last_error)
            if resp.status_code == 429:
                self._block("Rate-Limit des Controllers erreicht (HTTP 429)", 300)
                raise IntegrationError(self.last_error)
        self._block("Integration API nicht gefunden (Controller zu alt oder falsche URL)", 900)
        raise IntegrationError(self.last_error)

    async def _get(self, path: str, params: Optional[dict] = None) -> Any:
        now = time.time()
        if now < self._blocked_until:
            raise IntegrationError(f"{self.last_error} (gesperrt noch {int(self._blocked_until - now)} s)")
        prefix = await self._detect_prefix()
        resp = await self._raw_get(f"{self.base}{prefix}{path}", params)
        if resp.status_code in (401, 403):
            self._block(f"API-Key abgelehnt (HTTP {resp.status_code})", 900)
            raise IntegrationError(self.last_error)
        if resp.status_code == 429:
            self._block("Rate-Limit des Controllers erreicht (HTTP 429)", 300)
            raise IntegrationError(self.last_error)
        if resp.status_code == 404:
            raise IntegrationError(f"Nicht gefunden: {path}")
        resp.raise_for_status()
        return resp.json()

    async def _get_all(self, path: str) -> list[dict]:
        """Alle Seiten einer Liste (offset/limit/totalCount)."""
        out: list[dict] = []
        offset = 0
        for _ in range(MAX_PAGES):
            data = await self._get(path, {"offset": offset, "limit": PAGE_LIMIT})
            items = _items(data)
            out.extend(items)
            total = data.get("totalCount") if isinstance(data, dict) else None
            offset += len(items)
            if not items or total is None or offset >= int(total):
                break
        return out

    async def site_id(self) -> str:
        """ID der Site, deren Name/interne Referenz zu ``unifi_site`` passt (sonst die erste)."""
        if self._site_id:
            return self._site_id
        sites = await self._get_all("/sites")
        if not sites:
            raise IntegrationError("Keine Site gefunden")
        want = self.site.lower()
        chosen = next((s for s in sites if str(s.get("internalReference", "")).lower() == want
                       or str(s.get("name", "")).lower() == want or str(s.get("id", "")).lower() == want), None)
        if chosen is None:
            chosen = sites[0]
            if len(sites) > 1:
                log.info("Site '%s' nicht gefunden, nutze '%s'", self.site, chosen.get("name"))
        self._site_id = str(chosen.get("id"))
        return self._site_id

    async def get_devices(self) -> list[dict]:
        sid = await self.site_id()
        return await self._get_all(f"/sites/{sid}/devices")

    async def get_device(self, device_id: str) -> dict:
        sid = await self.site_id()
        data = await self._get(f"/sites/{sid}/devices/{device_id}")
        return data if isinstance(data, dict) else {}

    async def get_device_stats(self, device_id: str) -> dict:
        """Aktuelle Statistik eines Geräts. Pfad laut OpenAPI ``…/statistics/latest``,
        manche Beschreibungen nennen ``…/statistics`` - beides wird probiert."""
        sid = await self.site_id()
        suffixes = (self._stats_suffix,) if self._stats_suffix else ("/statistics/latest", "/statistics")
        last: Optional[Exception] = None
        for suffix in suffixes:
            try:
                data = await self._get(f"/sites/{sid}/devices/{device_id}{suffix}")
            except IntegrationError as e:
                last = e
                continue
            self._stats_suffix = suffix
            return data if isinstance(data, dict) else {}
        raise last or IntegrationError("Statistik nicht verfügbar")

    async def get_clients(self) -> list[dict]:
        sid = await self.site_id()
        return await self._get_all(f"/sites/{sid}/clients")

    async def close(self) -> None:
        await self._client.aclose()
