"""Gemeinsamer UniFi-Client für alle Collectors (wird bei geänderten Zugangsdaten neu angelegt)."""
from __future__ import annotations

import asyncio
from typing import Optional

from nc.core.registry import register_shutdown
from nc.unifi.client import UnifiClient

_client: Optional[UnifiClient] = None
_sig: Optional[tuple] = None
_lock: Optional[asyncio.Lock] = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def ensure_client(s: dict) -> Optional[UnifiClient]:
    """Client passend zu den aktuellen Einstellungen, oder None wenn deaktiviert/unvollständig."""
    global _client, _sig
    async with _get_lock():
        if not s["unifi_enabled"] or not s["unifi_controller_url"] or not s["unifi_username"]:
            await _close_locked()
            return None
        sig = (s["unifi_controller_url"], s["unifi_username"], s["unifi_password"],
               s["unifi_site"], s["unifi_verify_ssl"])
        if _client is None or sig != _sig:
            await _close_locked()
            _client = UnifiClient(sig[0], sig[1], sig[2], site=sig[3], verify_ssl=sig[4])
            _sig = sig
        return _client


async def _close_locked() -> None:
    global _client, _sig
    if _client is not None:
        await _client.close()
    _client, _sig = None, None


@register_shutdown
async def close() -> None:
    global _lock
    await _close_locked()
    _lock = None
