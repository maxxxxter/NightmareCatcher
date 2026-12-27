"""Historie eines anderen PCs übernehmen (Server-Seite des Rollenwechsels, P14).

Wird ein anderer PC Heimnetz-Server, lädt der bisher lokale PC seine Historie
einmalig hierher hoch (Konzept 2.1, Regel 2). Nur mit Server-Modul, geschützt
wie alle Agent-Endpunkte (Agent-Token, ``core.auth.require_agent``).

- ``GET  /api/v2/migration/history?source=<Geräte-ID>``  Stand je Tabelle (zum Weitermachen)
- ``POST /api/v2/migration/history/batch``                ein Stapel einer Tabelle
- ``POST /api/v2/migration/history/finish``               Abschluss
- ``GET  /api/v2/migration/imports``                      übernommene PCs (Anzeige)
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from nc.core.auth import require_agent
from nc.core.registry import register_router
from nc.db.conn import query
from nc.migration import importer
from nc.migration.tables import BY_NAME, MAX_BATCH_ROWS

router = APIRouter(tags=["migration"])
register_router(router)

SOURCE_PATTERN = r"^[A-Za-z0-9._:-]{1,80}$"


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class HistoryTableOut(_M):
    last_rowid: int = 0
    last_ts: Optional[float] = None
    imported: int = 0
    skipped: int = 0


class HistoryStatusOut(_M):
    source_id: str
    source_name: Optional[str] = None
    started_ts: Optional[float] = None
    finished_ts: Optional[float] = None
    tables: dict[str, HistoryTableOut] = Field(default_factory=dict)


class HistoryBatchIn(_M):
    source: str = Field(pattern=SOURCE_PATTERN, description="Feste Geräte-ID des hochladenden PCs")
    source_name: str = Field("", max_length=80)
    table: str = Field(min_length=1, max_length=40)
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_BATCH_ROWS)
    restart: bool = Field(False, description="rowids neu vergeben: Marke dieser Tabelle zurücksetzen")


class HistoryBatchOut(_M):
    imported: int
    skipped: int
    last_rowid: int


class HistoryFinishIn(_M):
    source: str = Field(pattern=SOURCE_PATTERN)
    source_name: str = Field("", max_length=80)


@router.get("/api/v2/migration/history", response_model=HistoryStatusOut, dependencies=[Depends(require_agent)])
def history_status(source: str = Query(..., pattern=SOURCE_PATTERN)) -> dict:
    return importer.status(source)


@router.post("/api/v2/migration/history/batch", response_model=HistoryBatchOut,
             dependencies=[Depends(require_agent)])
def history_batch(payload: HistoryBatchIn) -> dict:
    if payload.table not in BY_NAME:
        raise HTTPException(status_code=422, detail=f"Unbekannte Tabelle: {payload.table}")
    return importer.import_batch(payload.source, payload.source_name.strip(), payload.table, payload.rows,
                                 restart=payload.restart)


@router.post("/api/v2/migration/history/finish", response_model=HistoryStatusOut,
             dependencies=[Depends(require_agent)])
def history_finish(payload: HistoryFinishIn) -> dict:
    return importer.finish(payload.source, payload.source_name.strip())


@router.get("/api/v2/migration/imports", response_model=list[HistoryStatusOut])
def history_imports() -> list[dict]:
    """Von welchen PCs Historie übernommen wurde (neueste zuerst)."""
    rows = query("SELECT source_id FROM history_import_sources ORDER BY started_ts DESC LIMIT 50")
    return [importer.status(r["source_id"]) for r in rows]
