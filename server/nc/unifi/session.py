"""Gemeinsame UniFi-Clients für alle Collectors (werden bei geänderten Zugangsdaten neu angelegt).

- ``ensure_client(s)``: alte API (Nur-Lese-Konto), None ohne Konto.
- ``ensure_integration(s)``: Integration API, None ohne API-Key.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from nc.core.registry import register_shutdown
from nc.unifi.client import UnifiClient
from nc.unifi.integration import IntegrationClient

_client: Optional[UnifiClient] = None
_sig: Optional[tuple] = None
_int_client: Optional[IntegrationClient] = None
_int_sig: Optional[tuple] = None
_lock: Optional[asyncio.Lock] = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def ensure_client(s: dict) -> Optional[UnifiClient]:
    """Client der alten API passend zu den Einstellungen, oder None wenn deaktiviert/unvollständig."""
    global _client, _sig
    async with _get_lock():
        if not s["unifi_enabled"] or not s["unifi_controller_url"] or not s["unifi_username"]:
            await _close_legacy()
            return None
        sig = (s["unifi_controller_url"], s["unifi_username"], s["unifi_password"],
               s["unifi_site"], s["unifi_verify_ssl"])
        if _client is None or sig != _sig:
            await _close_legacy()
            _client = UnifiClient(sig[0], sig[1], sig[2], site=sig[3], verify_ssl=sig[4])
            _sig = sig
        return _client


async def ensure_integration(s: dict) -> Optional[IntegrationClient]:
    """Client der Integration API, oder None ohne API-Key."""
    global _int_client, _int_sig
    async with _get_lock():
        key = s.get("unifi_api_key") or ""
        if not s["unifi_enabled"] or not s["unifi_controller_url"] or not key:
            await _close_integration()
            return None
        sig = (s["unifi_controller_url"], key, s["unifi_site"], s["unifi_verify_ssl"])
        if _int_client is None or sig != _int_sig:
            await _close_integration()
            _int_client = IntegrationClient(sig[0], sig[1], site=sig[2], verify_ssl=sig[3])
            _int_sig = sig
        return _int_client


async def _close_legacy() -> None:
    global _client, _sig
    if _client is not None:
        await _client.close()
    _client, _sig = None, None


async def _close_integration() -> None:
    global _int_client, _int_sig
    if _int_client is not None:
        await _int_client.close()
    _int_client, _int_sig = None, None


@register_shutdown
async def close() -> None:
    global _lock
    await _close_legacy()
    await _close_integration()
    _lock = None
