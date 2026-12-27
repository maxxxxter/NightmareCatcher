"""App-Fabrik: bindet alle Router und Loops der Paketordner automatisch ein.

Kein Paket ändert diese Datei. Neue Endpunkte/Loops entstehen durch neue
Module in nc/api, nc/collectors, nc/unifi, nc/diagnosis, nc/bridge, nc/notify,
die sich über nc.core.registry registrieren.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import pkgutil
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import nc  # noqa: F401 - hängt common/ in sys.path ein
from ncommon.version import APP_VERSION

from nc import db
from nc.core import maintenance  # noqa: F401 - registriert Basis-Loops
from nc.core.config import Config, load_config
from nc.core.registry import REGISTRY, supervise
from nc.core.access import AccessMiddleware
from nc.core.security import SecurityMiddleware
from nc.settings import store as settings

log = logging.getLogger("nc.app")

PACKAGES = ("nc.api", "nc.collectors", "nc.unifi", "nc.diagnosis", "nc.bridge", "nc.notify")


def discover() -> list[str]:
    """Importiert alle Module der Paketordner (Selbst-Registrierung). Fehler in einem
    Paketmodul werden geloggt und stoppen den Server nicht."""
    loaded = []
    for pkg_name in PACKAGES:
        pkg = importlib.import_module(pkg_name)
        for info in pkgutil.walk_packages(pkg.__path__, prefix=f"{pkg_name}."):
            if info.name.rsplit(".", 1)[-1].startswith("test"):
                continue
            try:
                importlib.import_module(info.name)
                loaded.append(info.name)
            except Exception:  # noqa: BLE001
                log.exception("Modul %s konnte nicht geladen werden", info.name)
    return loaded


def _static_dir() -> Path:
    # PyInstaller-Onefile: Dateien liegen im entpackten Temp-Verzeichnis.
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "static"


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _add_contract_stubs(app: FastAPI) -> None:
    from nc.api._contract import CONTRACT
    from nc.api.models import NotImplementedOut

    # Pfade direkt aus den registrierten Routern lesen: neuere FastAPI-Versionen
    # klappen eingebundene Router nicht mehr in app.router.routes auf.
    existing = set()
    route_lists = [app.router.routes] + [r.routes for r in REGISTRY.routers.values()]
    for routes in route_lists:
        for r in routes:
            for method in getattr(r, "methods", None) or ():
                existing.add((method, _norm(getattr(r, "path", ""))))
    for method, path, package, model, summary in CONTRACT:
        if (method, _norm(path)) in existing:
            continue

        def make(p=path, pk=package):
            async def stub() -> JSONResponse:
                return JSONResponse(status_code=501, content=NotImplementedOut(endpoint=p, package=pk).model_dump())
            return stub

        app.add_api_route(path, make(), methods=[method], response_model=model, summary=f"{summary} [{package}]",
                          tags=[f"vertrag-{package}"], responses={501: {"model": NotImplementedOut}})


def create_app(cfg: Optional[Config] = None, start_loops: Optional[bool] = None,
               init_db: bool = True) -> FastAPI:
    """Baut die App. start_loops=None: Loops laufen, außer NC_NO_LOOPS=1 ist gesetzt.
    init_db=False: DB/Settings werden vom Aufrufer (Tests) bereitgestellt."""
    cfg = cfg or load_config()
    if start_loops is None:
        start_loops = os.environ.get("NC_NO_LOOPS") != "1"
    discover()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if init_db:
            db.init(cfg.database.path)
            settings.seed_from_bootstrap(cfg)
        for hook in list(REGISTRY.startup.values()):
            await hook()
        tasks = [asyncio.create_task(supervise(info), name=f"loop:{info.name}")
                 for info in REGISTRY.loops.values()] if start_loops else []
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for hook in list(REGISTRY.shutdown.values()):
                try:
                    await hook()
                except Exception:  # noqa: BLE001
                    log.exception("Shutdown-Hook fehlgeschlagen")

    app = FastAPI(title="NightmareCatcher", version=APP_VERSION, lifespan=lifespan)
    app.add_middleware(AccessMiddleware)    # Stufe 1/2 und lokales Sitzungs-Token (P11), innen
    app.add_middleware(SecurityMiddleware)  # Origin-Prüfung, Clickjacking-Header, Größenlimit (außen)
    for key in sorted(REGISTRY.routers):
        app.include_router(REGISTRY.routers[key])
    _add_contract_stubs(app)

    static_dir = _static_dir()

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/settings", include_in_schema=False)
    async def settings_page() -> RedirectResponse:
        # Die alte Einstellungsseite ist in der neuen Oberfläche aufgegangen.
        return RedirectResponse("/#/settings", status_code=307)

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(static_dir / "favicon-32.png", media_type="image/png")

    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")
    return app
