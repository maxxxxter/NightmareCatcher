"""P14: Rolle dieser Instanz, Abfrager-Regel und Ruhen der Loops."""
import asyncio
import time

import pytest

from tests.p14.test_p14_history import SRC, BridgeTransport, seed_local, server_db  # noqa: F401 - Fixture


@pytest.fixture()
def local_pc(stage_local):
    from nc.core import role
    role.reset()
    yield
    role.reset()


# ------------------------------------------------------------------ Rolle

def test_default_is_standalone_and_polls_unifi(local_pc):
    from nc.core import role
    assert role.current() == "standalone"
    assert role.unifi_poller_allowed() is True
    assert role.loop_allowed("unifi_poll") and role.loop_allowed("local_measure")


def test_switch_to_agent_pauses_own_evaluation(local_pc):
    from nc.core import role
    st = role.switch_to_agent("192.168.1.10:8000", "tok", "Keller-PC")
    assert st["role"] == "agent" and st["upstream"] == {"url": "http://192.168.1.10:8000", "name": "Keller-PC",
                                                        "token_set": True}
    assert st["upload"]["state"] == "pending"
    assert role.upstream() == {"url": "http://192.168.1.10:8000", "agent_token": "tok"}
    # Regel 1: als Agent fragt diese Instanz UniFi nicht ab
    assert role.unifi_poller_allowed() is False
    for name in ("unifi_poll", "server_ping", "diagnosis", "notify_dispatch", "mail_report",
                 "bridge_prometheus", "notify_mqtt"):
        assert role.loop_allowed(name) is False, name
    # Messung an diesem PC läuft weiter und meldet an den Server
    for name in ("prune", "update_check", "history_upload", "local_measure"):
        assert role.loop_allowed(name) is True, name


def test_switch_back_to_standalone(local_pc):
    from nc.core import role
    role.switch_to_agent("http://192.168.1.10:8000", "tok")
    st = role.switch_to_standalone()
    assert st["role"] == "standalone" and st["upstream"] is None
    assert st["last_upstream"]["url"] == "http://192.168.1.10:8000"
    assert role.unifi_poller_allowed() is True and role.upstream() is None


def test_server_cannot_become_agent(nc_db):
    """Stufe 2 (Server-Modul an): Wechsel abgelehnt."""
    from nc.core import role
    with pytest.raises(role.RoleError, match="selbst Heimnetz-Server"):
        role.switch_to_agent("192.168.1.10:8000", "tok")
    assert role.current() == "standalone"


def test_server_module_wins_over_stored_agent_role(local_pc):
    from nc.core import role
    from nc.settings import store
    role.switch_to_agent("192.168.1.10:8000", "tok")
    store.update({"server_module_enabled": True})
    assert role.current() == "standalone" and role.unifi_poller_allowed()


@pytest.mark.parametrize("raw,expected", [
    ("192.168.1.10:8000", "http://192.168.1.10:8000"),
    ("http://nc-server.local:8000/", "http://nc-server.local:8000"),
    ("https://[fd00::1]:8443", "https://[fd00::1]:8443"),
])
def test_normalize_url(raw, expected):
    from nc.core import role
    assert role.normalize_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "http://host:99999", "ftp://x", "http://user:pw@host", "http://host/pfad", "http://host?x=1", "http://"])
def test_normalize_url_rejects(raw):
    from nc.core import role
    with pytest.raises(role.RoleError):
        role.normalize_url(raw)


def test_new_server_restarts_upload_same_server_keeps_done(local_pc):
    from nc.core import role
    role.switch_to_agent("192.168.1.10:8000", "tok")
    role.set_values(upload_state="done", upload_finished_ts=1.0)
    assert role.switch_to_agent("192.168.1.10:8000", "tok")["upload"]["state"] == "done"
    assert role.switch_to_agent("192.168.1.11:8000", "tok")["upload"]["state"] == "pending"


# ------------------------------------------------------------------ Hochladen mit Zustand

def test_attempt_records_done(local_pc, server_db, monkeypatch):  # noqa: F811
    from nc.core import role
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    monkeypatch.setattr(uploader, "HttpTransport", lambda url, token: BridgeTransport(server_db))
    seed_local()
    role.switch_to_agent("192.168.1.10:8000", "tok")
    assert uploader.attempt() is True
    st = role.state()
    assert st["upload"]["state"] == "done" and st["upload"]["finished_ts"]
    assert st["upload"]["progress"]["measurements"]["imported"] == 5
    assert st["upload"]["progress"]["measurements"]["remaining"] == 0


def test_attempt_transient_error_stays_pending(local_pc, monkeypatch):
    from nc.core import role
    from nc.migration import uploader

    class Down:
        def __init__(self, *a):
            pass

        def status(self, source_id):
            raise uploader.UploadError("Server nicht erreichbar: ConnectError")

        def close(self):
            pass
    monkeypatch.setattr(uploader, "HttpTransport", Down)
    role.switch_to_agent("192.168.1.10:8000", "tok")
    assert uploader.attempt() is False
    st = role.state()["upload"]
    assert st["state"] == "pending" and "nicht erreichbar" in st["error"] and st["attempts"] == 1


def test_attempt_permanent_error_stops(local_pc, monkeypatch):
    from nc.core import role
    from nc.migration import uploader

    class BadToken:
        def __init__(self, *a):
            pass

        def status(self, source_id):
            raise uploader.UploadError("Der Server hat das Agent-Token abgelehnt.", permanent=True)

        def close(self):
            pass
    monkeypatch.setattr(uploader, "HttpTransport", BadToken)
    role.switch_to_agent("192.168.1.10:8000", "tok")
    assert uploader.attempt() is False
    assert role.state()["upload"]["state"] == "failed"
    assert role.retry_upload()["upload"]["state"] == "pending"


def test_upload_snapshot_excludes_role_event(local_pc, server_db, monkeypatch):  # noqa: F811
    """Das Ereignis „Dieser PC meldet jetzt als Agent …“ entsteht nach dem Stand beim
    Wechsel und wird nicht hochgeladen (auf dem Server stünde es sonst ohne Bezug)."""
    from nc.core import role
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    seed_local()
    role.switch_to_agent("192.168.1.10:8000", "tok")
    uploader.run_once(transport=BridgeTransport(server_db))
    msgs = [r["message"] for r in server_db.execute("SELECT message FROM events").fetchall()]
    assert not any("meldet jetzt als Agent" in m for m in msgs)


def test_http_transport_maps_errors():
    import httpx

    from nc.migration.uploader import HttpTransport, UploadError

    def handler(request):
        code = {"/a": 401, "/b": 409, "/c": 503}[request.url.path]
        return httpx.Response(code, json={"detail": "x"})
    t = HttpTransport("http://srv", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    for path, permanent in (("/a", True), ("/b", True), ("/c", False)):
        with pytest.raises(UploadError) as e:
            t._call("GET", path)
        assert e.value.permanent is permanent


def test_http_transport_sends_agent_token():
    import httpx

    from nc.migration.uploader import HttpTransport
    seen = {}

    def handler(request):
        seen["token"] = request.headers.get("x-agent-token")
        seen["source"] = request.url.params.get("source")
        return httpx.Response(200, json={"source_id": "x", "tables": {}})
    t = HttpTransport("http://srv:8000", "geheim", client=httpx.Client(transport=httpx.MockTransport(handler)))
    t.status(SRC)
    assert seen == {"token": "geheim", "source": SRC}


# ------------------------------------------------------------------ Loop-Aufsicht

def test_supervise_pauses_and_resumes_loop(monkeypatch):
    from nc.core import registry
    monkeypatch.setattr(registry, "GATE_CHECK_S", 0.02)
    allowed = {"v": True}
    runs = {"started": 0, "cancelled": 0}

    async def loop_fn():
        runs["started"] += 1
        try:
            while True:
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            runs["cancelled"] += 1
            raise

    info = registry.LoopInfo(name="unifi_poll", fn=loop_fn, module="t")
    registry.set_loop_gate(lambda name: allowed["v"])

    async def scenario():
        task = asyncio.create_task(registry.supervise(info, min_backoff=0.01))
        await asyncio.sleep(0.1)
        assert info.running and not info.paused and runs["started"] == 1
        allowed["v"] = False
        await asyncio.sleep(0.15)
        assert info.paused and not info.running and runs["cancelled"] == 1
        allowed["v"] = True
        await asyncio.sleep(0.15)
        assert info.running and not info.paused and runs["started"] == 2
        assert info.restarts == 0 and info.last_error is None   # Ruhen ist kein Absturz
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    try:
        asyncio.run(scenario())
    finally:
        from nc.core import role
        registry.set_loop_gate(role.loop_allowed)


def test_gate_installed_by_discovery(nc_app):
    from nc.core import registry, role
    assert registry._gate is role.loop_allowed
    assert "history_upload" in registry.REGISTRY.loops


def test_loops_endpoint_reports_paused(local_pc, clients):
    from nc.core import registry, role
    _, local = clients
    role.switch_to_agent("192.168.1.10:8000", "tok")
    info = registry.REGISTRY.loops["unifi_poll"]
    old = info.paused
    info.paused = True
    try:
        rows = {r["name"]: r for r in local.get("/api/v2/admin/loops").json()}
        assert rows["unifi_poll"]["paused"] is True
    finally:
        info.paused = old
    assert "unifi_poll" in role.state()["paused_loops"]
    assert "history_upload" not in role.state()["paused_loops"]


# ------------------------------------------------------------------ Bedien-API am PC

def test_role_api_flow(local_pc, clients):
    _, local = clients
    r = local.get("/api/v2/role")
    assert r.status_code == 200 and r.json()["role"] == "standalone" and r.json()["unifi_poller"] is True
    r = local.post("/api/v2/role/agent", json={"server_url": "192.168.1.10:8000", "agent_token": "s3cr3t-xyz"})
    assert r.status_code == 200 and r.json()["role"] == "agent" and r.json()["unifi_poller"] is False
    assert "s3cr3t" not in r.text   # Token wird nie zurückgegeben
    r = local.post("/api/v2/role/upload/retry")
    assert r.status_code == 200 and r.json()["upload"]["state"] == "pending"
    r = local.post("/api/v2/role/standalone")
    assert r.status_code == 200 and r.json()["role"] == "standalone"


def test_role_api_needs_session(local_pc, nc_app):
    from fastapi.testclient import TestClient
    c = TestClient(nc_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    assert c.post("/api/v2/role/agent", json={"server_url": "x:1"}).status_code == 401


def test_role_api_refuses_on_server(clients):
    _, local = clients   # Stufe 2
    r = local.post("/api/v2/role/agent", json={"server_url": "192.168.1.10:8000"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "role_change_refused"


def test_role_api_rejects_bad_url(local_pc, clients):
    _, local = clients
    r = local.post("/api/v2/role/agent", json={"server_url": "http://u:p@host:1"})
    assert r.status_code == 409


def test_check_server(local_pc):
    import httpx

    from nc.api.role import check_server

    def server(stage, token_ok=True):
        def handler(request):
            if request.url.path == "/api/v2/meta/capabilities":
                return httpx.Response(200, json={"stage": stage})
            if request.url.path == "/api/version":
                return httpx.Response(200, json={"current": "2.1.0", "latest": None})
            if request.url.path == "/api/v2/migration/history":
                if not token_ok:
                    return httpx.Response(401, json={"detail": "x"})
                return httpx.Response(200, json={"source_id": "x", "tables": {}})
            return httpx.Response(404)
        return httpx.Client(transport=httpx.MockTransport(handler))

    ok = check_server("192.168.1.10:8000", "tok", client=server("server"))
    assert ok["ok"] and ok["token_ok"] and ok["version"] == "2.1.0"
    local = check_server("192.168.1.10:8000", "tok", client=server("local"))
    assert not local["ok"] and local["server_module"] is False
    bad = check_server("192.168.1.10:8000", "falsch", client=server("server", token_ok=False))
    assert not bad["ok"] and bad["token_ok"] is False

    def down(request):
        raise httpx.ConnectError("nein")
    off = check_server("192.168.1.10:8000", "", client=httpx.Client(transport=httpx.MockTransport(down)))
    assert not off["ok"] and off["reachable"] is False


# ------------------------------------------------------------------ Codex-Funde (PR 22)

def test_return_to_same_server_uploads_again(local_pc):
    """Fertig, zurück zur eigenen Auswertung, wieder Agent desselben Servers: neue
    Historie seit dem letzten Mal muss auch hoch."""
    from nc.core import role
    role.switch_to_agent("192.168.1.10:8000", "tok")
    role.set_values(upload_state="done")
    assert role.switch_to_agent("192.168.1.10:8000", "tok")["upload"]["state"] == "done"   # gleiche Sitzung
    role.switch_to_standalone()
    assert role.switch_to_agent("192.168.1.10:8000", "tok")["upload"]["state"] == "pending"


def test_stale_attempt_does_not_overwrite_new_target(local_pc, server_db, monkeypatch):  # noqa: F811
    """Wechselt das Ziel während eines laufenden Versuchs, bricht der alte ab und
    schreibt weder Fortschritt noch "fertig" in den Zustand des neuen Ziels."""
    from nc.core import role
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    seed_local()
    role.switch_to_agent("192.168.1.10:8000", "tok")

    class SwitchMidway(BridgeTransport):
        def batch(self, payload):
            res = super().batch(payload)
            if self.calls == 1:
                role.switch_to_agent("192.168.1.99:8000", "tok2")   # Nutzer wählt anderen Server
            return res
    monkeypatch.setattr(uploader, "HttpTransport", lambda url, token: SwitchMidway(server_db))
    assert uploader.attempt() is False
    st = role.state()
    assert st["upstream"]["url"] == "http://192.168.1.99:8000"
    assert st["upload"]["state"] == "pending" and st["upload"]["progress"] == {} and st["upload"]["error"] is None


def test_supervise_awaits_child_cleanup_on_shutdown(monkeypatch):
    from nc.core import registry
    monkeypatch.setattr(registry, "GATE_CHECK_S", 0.05)
    order = []

    async def loop_fn():
        try:
            while True:
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            await asyncio.sleep(0.05)      # Aufräumen dauert (wie local_measure: Thread beenden)
            order.append("child-cleaned")
            raise

    info = registry.LoopInfo(name="x", fn=loop_fn, module="t")
    registry.set_loop_gate(None)

    async def scenario():
        task = asyncio.create_task(registry.supervise(info))
        await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        order.append("supervisor-done")
    try:
        asyncio.run(scenario())
    finally:
        from nc.core import role
        registry.set_loop_gate(role.loop_allowed)
    assert order == ["child-cleaned", "supervisor-done"]


def test_snapshot_taken_when_producers_quiet(local_pc, server_db, monkeypatch):  # noqa: F811
    """Der Stand fürs Hochladen entsteht erst beim ersten Versuch (Erzeuger ruhen), nicht
    beim Wechsel: eine Messung, die kurz nach dem Wechsel noch gespeichert wird, kommt mit."""
    from nc.core import registry, role
    from nc.db.conn import tx
    from nc.migration import uploader
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    monkeypatch.setattr(uploader, "HttpTransport", lambda url, token: BridgeTransport(server_db))
    seed_local()
    role.switch_to_agent("192.168.1.10:8000", "tok")
    assert role.get("upload_upto") is None
    with tx() as c:   # Messdurchlauf, der gerade noch fertig wurde
        c.execute("""INSERT INTO measurements (ts, device_name, floor, target_label, target_ip, sent_count,
                     received_count, loss_percent) VALUES (?, 'Buero', 'EG', 'Internet', '1.1.1.1', 8, 8, 0)""",
                  (time.time(),))
    info = registry.REGISTRY.loops["unifi_poll"]
    old = info.running
    info.running = True
    try:
        assert role.producers_quiet() is False
    finally:
        info.running = old
    assert role.producers_quiet() is True
    assert uploader.attempt() is True
    n = server_db.execute("SELECT COUNT(*) FROM measurements WHERE target_label = 'Internet'").fetchone()[0]
    assert n == 1


# ------------------------------------------------- Messung als Agent (meldet an den Server)

def _upstream_core(handler, results=None):
    import httpx

    from nc.collectors import local_measure as lm
    from nc.settings import store
    from ncommon.measure import probe
    from tests.local.test_local_measure import _fake_measure
    cfg = lm.with_role(lm.build_cfg(store.get_all(mask_secrets=False)))
    assert cfg.get("upstream"), "Rolle agent erwartet"
    return lm.UpstreamMeasureCore(cfg, probe.build_targets(cfg), log=lm._log, device_id=SRC,
                                  measure_fn=_fake_measure(results), wlan_fn=lambda: None, mac_fn=None,
                                  upstream=cfg["upstream"], client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_agent_role_measures_and_reports_upstream(local_pc):
    """Als Agent misst der PC weiter und meldet an den Server (mit Token und Geräte-ID),
    nicht in die eigene Datenbank; ein Ausfall wird überbrückt und nachgeliefert."""
    import json as _json

    import httpx

    from nc.collectors import local_measure as lm
    from nc.core import role
    from nc.db.conn import query_one
    role.switch_to_agent("192.168.1.10:8000", "s3cr3t-xyz", "Keller-PC")
    assert role.loop_allowed("local_measure") is True
    seen, down = [], {"on": True}

    def handler(req: httpx.Request) -> httpx.Response:
        if down["on"]:
            raise httpx.ConnectError("weg")
        seen.append((req.url.path, req.headers.get("x-agent-token"), _json.loads(req.content)))
        return httpx.Response(200, json={"status": "ok", "commands": [{"id": 7, "kind": "measure_now",
                                                                        "payload": {}}]})
    core = _upstream_core(handler)
    try:
        before = query_one("SELECT COUNT(*) AS n FROM measurements")["n"]
        core.cycle()                     # Server weg: im Speicher
        assert not seen and len(core._pending) == 1 and core.can_poll() is False
        down["on"] = False
        core.cycle()                     # wieder da: aktuelle + nachgelieferte Meldung
        reports = [body for p, _, body in seen if p == "/api/report"]
        assert len(reports) == 2 and all(b["device_id"] == SRC for b in reports)
        assert all(tok == "s3cr3t-xyz" for _, tok, _ in seen)
        assert "/api/v2/agent/commands/7/result" in [p for p, _, _ in seen]   # Auftrag vom Server erledigt
        assert not core._pending and core.can_poll() is True
        assert query_one("SELECT COUNT(*) AS n FROM measurements")["n"] == before   # eigene DB unberührt
        assert lm.owns_device(SRC) is False
    finally:
        core.stop()
        core.close()


def test_make_core_follows_role(local_pc):
    from nc.collectors import local_measure as lm
    from nc.core import role
    from nc.settings import store
    cfg = lm.build_cfg(store.get_all(mask_secrets=False))
    assert lm.with_role(cfg) is cfg
    core = lm._make_core(lm.with_role(cfg))
    try:
        assert isinstance(core, lm.LocalMeasureCore)
    finally:
        core.close()
    role.switch_to_agent("192.168.1.10:8000", "s3cr3t-xyz")
    cfg2 = lm.with_role(cfg)
    assert cfg2 != cfg and cfg2["upstream"]["url"] == "http://192.168.1.10:8000"
    core = lm._make_core(cfg2)
    try:
        assert isinstance(core, lm.UpstreamMeasureCore)
    finally:
        core.close()


def test_local_core_stops_writing_after_switch(local_pc):
    """Ein Messkern aus der Zeit vor dem Wechsel schreibt nicht mehr in die eigene DB, und
    der Stand fürs Hochladen wartet, bis er ersetzt ist."""
    from nc.collectors import local_measure as lm
    from nc.core import role
    from nc.db.conn import query_one
    from tests.local.test_local_measure import install, make_core
    core = install(make_core())
    try:
        role.switch_to_agent("192.168.1.10:8000", "s3cr3t-xyz")
        before = query_one("SELECT COUNT(*) AS n FROM measurements")["n"]
        core.cycle()
        assert query_one("SELECT COUNT(*) AS n FROM measurements")["n"] == before
        assert role.producers_quiet() is False
    finally:
        lm.reset()
    assert role.producers_quiet() is True


def test_token_change_starts_new_upload_session(local_pc, server_db, monkeypatch):  # noqa: F811
    """Neues Token während eines laufenden Versuchs: Die 401 des alten Tokens darf den
    neuen Zustand nicht auf "failed" setzen."""
    from nc.core import role
    from nc.migration import uploader
    from nc.migration.uploader import UploadError
    monkeypatch.setattr(uploader, "source_identity", lambda: (SRC, "Buero"))
    seed_local()
    role.switch_to_agent("192.168.1.10:8000", "alt")
    session = role.get("upload_session")

    class OldToken(BridgeTransport):
        def status(self, source):
            role.switch_to_agent("192.168.1.10:8000", "neu")   # Nutzer korrigiert das Token
            raise UploadError("Agent-Token abgelehnt", permanent=True)
    monkeypatch.setattr(uploader, "HttpTransport", lambda url, token: OldToken(server_db))
    assert uploader.attempt() is False
    assert role.get("upload_session") != session
    st = role.state()
    assert st["upload"]["state"] == "pending" and st["upload"]["error"] is None
    # Gleiches Ziel, gleiches Token: Sitzung bleibt
    s2 = role.get("upload_session")
    role.switch_to_agent("192.168.1.10:8000", "neu")
    assert role.get("upload_session") == s2


def test_new_token_keeps_buffered_reports(local_pc):
    """Wird das Token korrigiert, ersetzt _ensure_core den Messkern; zurückgehaltene
    Meldungen dürfen dabei nicht verloren gehen."""
    from nc.collectors import local_measure as lm
    from nc.core import role
    from nc.settings import store
    base = lm.build_cfg(store.get_all(mask_secrets=False))
    role.switch_to_agent("192.168.1.10:8000", "alt")
    try:
        old = lm._ensure_core(lm.with_role(base))
        old._pending.extend([{"n": 1}, {"n": 2}])
        role.switch_to_agent("192.168.1.10:8000", "neu")
        new = lm._ensure_core(lm.with_role(base))
        assert new is not old and new.headers["X-Agent-Token"] == "neu"
        assert list(new._pending) == [{"n": 1}, {"n": 2}]
        # anderer Server: Meldungen dieses PCs gehen dorthin nach
        new._pending.append({"n": 3})
        role.switch_to_agent("192.168.1.99:8000", "neu")
        other = lm._ensure_core(lm.with_role(base))
        assert other.url == "http://192.168.1.99:8000" and len(other._pending) == 3
        # zurück zur eigenen Auswertung: lokaler Kern ohne Puffer
        role.switch_to_standalone()
        assert isinstance(lm._ensure_core(lm.with_role(base)), lm.LocalMeasureCore)
    finally:
        lm._stop_core_sync()


def test_return_to_standalone_stores_buffered_reports(local_pc):
    """Server weg, Meldungen im Speicher, dann „Wieder selbst auswerten“: Die
    zurückgehaltenen Meldungen landen in der eigenen Datenbank."""
    import time as _t

    import httpx

    from nc.collectors import local_measure as lm
    from nc.core import role
    from nc.db.conn import query_one
    from nc.settings import store
    role.switch_to_agent("192.168.1.10:8000", "tok")

    def handler(req):
        raise httpx.ConnectError("weg")
    up = _upstream_core(handler)
    up.cycle()
    up.cycle()
    assert len(up._pending) == 2
    lm._core, lm._started_ts = up, _t.time()
    before = query_one("SELECT COUNT(*) AS n FROM measurements")["n"]
    try:
        role.switch_to_standalone()
        core = lm._ensure_core(lm.with_role(lm.build_cfg(store.get_all(mask_secrets=False))))
        assert isinstance(core, lm.LocalMeasureCore)
        per_report = len(up.targets)
        assert query_one("SELECT COUNT(*) AS n FROM measurements")["n"] == before + 2 * per_report
    finally:
        lm._stop_core_sync()
