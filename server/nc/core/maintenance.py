"""Wartungs-Loops der Basis: Datenbank-Bereinigung und Update-Check."""
from __future__ import annotations

import asyncio
import logging
import time

from ncommon.version import GITHUB_REPO

from nc.core import state
from nc.core.registry import register_loop
from nc.db import retention

log = logging.getLogger("nc.maintenance")


@register_loop("prune")
async def prune_loop() -> None:
    """Stündliche Bereinigung nach den Fristen in db/retention.py."""
    while True:
        try:
            await asyncio.to_thread(retention.prune, time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("Datenbank-Bereinigung fehlgeschlagen: %s", e)
        await asyncio.sleep(3600)


@register_loop("update_check")
async def update_check_loop() -> None:
    """Prüft täglich, ob auf GitHub eine neuere Version veröffentlicht wurde (nur Hinweis)."""
    import httpx
    while True:
        try:
            async with httpx.AsyncClient(timeout=10.0) as hc:
                resp = await hc.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                                    headers={"Accept": "application/vnd.github+json"})
                if resp.status_code == 200:
                    data = resp.json()
                    state.latest_release.update({"tag": data.get("tag_name"), "url": data.get("html_url"),
                                                 "checked": time.time()})
        except Exception as e:  # noqa: BLE001
            log.debug("Update-Check fehlgeschlagen: %s", e)
        await asyncio.sleep(24 * 3600)
