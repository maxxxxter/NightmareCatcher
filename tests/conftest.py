"""Gemeinsame Test-Fixtures (gehört der Basis B1).

    def test_x(nc_db):            # frische DB + Settings, Zustand zurückgesetzt
    def test_y(nc_app):           # App ohne Loops, DB wie nc_db
    def test_z(clients):          # (remote, local) TestClients gegen nc_app

Ausbaustufe (P11): nc_db schaltet das Server-Modul ein (Stufe 2), weil die meisten
Tests Agenten und Zugriffe aus dem Heimnetz prüfen. Stufe 1 (Werkszustand) mit der
Fixture ``stage_local``. Der lokale Client trägt ein gültiges Sitzungs-Token
(Header X-NC-Session), ``local_session_header()`` liefert ein weiteres.

Pakete legen eigene Tests unter tests/<paket>/ ab und nutzen diese Fixtures.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "server", ROOT / "common"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture()
def nc_db(tmp_path, monkeypatch):
    monkeypatch.setenv("NETDIAG_CONFIG", str(tmp_path / "nicht_vorhanden.yaml"))
    monkeypatch.setenv("NC_NO_LOOPS", "1")
    from nc import db
    from nc.core import auth, events, state
    from nc.core.config import Config
    from nc.settings import store
    db.init(str(tmp_path / "test.db"))
    store.invalidate_cache()
    store.seed_from_bootstrap(Config())
    store.update({"server_module_enabled": True})   # Stufe 2, siehe Kopf
    from nc.core import capabilities, session
    session.reset()
    capabilities.set_current_bind(None)
    events.reset()
    state.reset()
    from nc.core import runtime
    runtime.reset()                # Startart (P16): Desktop ohne Datenordner
    auth.reset_rate_limit()
    from nc.collectors import reset_all
    reset_all()                    # Zustand der UniFi-Collectors (P2)
    yield db
    db.close()
    store.invalidate_cache()


@pytest.fixture()
def nc_app(nc_db):
    from nc.app import create_app
    return create_app(start_loops=False, init_db=False)


@pytest.fixture()
def clients(nc_app):
    """(remote, local): Anfragen von einem anderen Gerät bzw. vom Server-PC selbst.
    Der lokale Client ruft wie der Browser am Server-PC http://127.0.0.1 auf (Host-Header
    zählt für die Lokal-Ausnahme, siehe core.auth.is_local)."""
    from fastapi.testclient import TestClient
    return (TestClient(nc_app, client=("192.168.1.50", 50000)),
            TestClient(nc_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000),
                       headers=local_session_header()))


def local_session_header() -> dict:
    """Header mit frischem, gültigem Sitzungs-Token (DB muss offen sein)."""
    from nc.core import session
    return {"X-NC-Session": session.issue_session()}


@pytest.fixture()
def session_header(nc_db) -> dict:
    """Header mit gültigem lokalem Sitzungs-Token (für eigene TestClients)."""
    return local_session_header()


@pytest.fixture()
def stage_local(nc_db):
    """Werkszustand: Server-Modul aus (Stufe 1)."""
    from nc.settings import store
    store.update({"server_module_enabled": False})
    yield
