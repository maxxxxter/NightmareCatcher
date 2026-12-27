"""P11: Rollen-Schalter (Server-Modul), capabilities, lokales Sitzungs-Token, Export-Bestätigung."""
import time

import pytest
from fastapi.testclient import TestClient

REPORT = {"device_name": "PC", "floor": "EG", "ts": 0, "measurements": [], "events": []}


def _local(app, headers=None):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), headers=headers or {})


def _remote(app):
    return TestClient(app, client=("192.168.1.50", 50000))


# --- Werkszustand und Migration -------------------------------------------------

def test_fresh_install_is_stage_local(tmp_path, monkeypatch):
    monkeypatch.setenv("NETDIAG_CONFIG", str(tmp_path / "x.yaml"))
    from nc import db
    from nc.core import capabilities
    from nc.core.config import Config
    from nc.settings import store
    db.init(str(tmp_path / "fresh.db"))
    store.invalidate_cache()
    try:
        store.seed_from_bootstrap(Config())
        assert store.get("server_module_enabled") is False
        assert capabilities.stage() == "local"
        store.seed_from_bootstrap(Config())          # zweiter Start ändert nichts
        assert capabilities.stage() == "local"
    finally:
        db.close()
        store.invalidate_cache()


def test_existing_install_stays_server(tmp_path, monkeypatch):
    """Bestands-DB (2.0/1.x) ohne den Schlüssel: Server-Modul bleibt an, auch nach weiteren Starts."""
    monkeypatch.setenv("NETDIAG_CONFIG", str(tmp_path / "x.yaml"))
    from nc import db
    from nc.core.config import Config
    from nc.db import repo_settings
    from nc.settings import store
    db.init(str(tmp_path / "old.db"))
    store.invalidate_cache()
    try:
        store.seed_from_bootstrap(Config())
        # Zustand einer 2.0-DB herstellen: Schlüssel fehlt, Merkliste existiert
        from nc.db.conn import tx
        with tx() as c:
            c.execute("DELETE FROM settings WHERE key = 'server_module_enabled'")
        store.invalidate_cache()
        assert repo_settings.has("_user_modified_keys")
        store.seed_from_bootstrap(Config())
        assert store.get("server_module_enabled") is True
        store.seed_from_bootstrap(Config())
        assert store.get("server_module_enabled") is True      # bleibt (als geändert markiert)
        store.update({"server_module_enabled": False})
        store.seed_from_bootstrap(Config())
        assert store.get("server_module_enabled") is False     # bewusste Wahl bleibt
    finally:
        db.close()
        store.invalidate_cache()


# --- capabilities ---------------------------------------------------------------

def test_capabilities_local(stage_local, nc_app):
    r = _local(nc_app).get("/api/v2/meta/capabilities")      # ohne Sitzung erreichbar
    assert r.status_code == 200
    d = r.json()
    assert d["stage"] == "local" and d["server_module_enabled"] is False
    assert d["access"]["session"] is False and d["access"]["admin_password_relevant"] is False
    f = d["features"]
    for fid in ("agents", "remote_access", "reports_24_7"):
        assert f[fid]["status"] == "unavailable" and f[fid]["requires_server_module"] is True
        assert f[fid]["hint"] == "Nur mit Server-Modul möglich"
    for fid in ("diagnosis", "device_watch", "gauges", "patterns", "notifications"):
        assert f[fid]["status"] == "limited" and f[fid]["hint"] == "Volle Funktion mit Server-Modul"
        assert f[fid]["detail"]
    for fid in ("local_measurement", "unifi_detectors", "speed_monitor_bridge", "settings"):
        assert f[fid]["status"] == "full" and f[fid]["hint"] is None


def test_capabilities_server(clients):
    remote, local = clients
    d = remote.get("/api/v2/meta/capabilities").json()
    assert d["stage"] == "server"
    assert all(v["status"] == "full" and v["hint"] is None for v in d["features"].values())
    assert d["access"]["admin_password_relevant"] is True
    assert local.get("/api/v2/meta/capabilities").json()["access"]["session"] is True


def test_capabilities_python_api(nc_db):
    from nc.core import capabilities as cap
    from nc.settings import store
    assert cap.is_available("agents")
    store.update({"server_module_enabled": False})
    assert not cap.is_available("agents") and cap.is_available("diagnosis")
    assert cap.status("diagnosis") == "limited" and cap.status("settings") == "full"
    with pytest.raises(KeyError):
        cap.require("gibt_es_nicht")
    dep = cap.require("agents")
    with pytest.raises(Exception) as ei:
        dep()
    assert ei.value.status_code == 409 and ei.value.detail["code"] == "server_module_required"


def test_bind_and_restart_required(nc_db):
    from nc.core import capabilities as cap
    from nc.settings import store
    assert cap.desired_bind_host("0.0.0.0") == "0.0.0.0"
    assert cap.restart_required() is False                    # nicht über run.py gestartet
    cap.set_current_bind("0.0.0.0", 8000, "0.0.0.0")
    assert cap.restart_required() is False
    store.update({"server_module_enabled": False})
    assert cap.desired_bind_host("0.0.0.0") == "127.0.0.1"
    assert cap.restart_required() is True
    cap.set_current_bind("127.0.0.1", 8000, "0.0.0.0")
    assert cap.restart_required() is False
    # Server-Modul an, aber config.yaml bindet bewusst an 127.0.0.1: kein Dauer-Neubinden
    store.update({"server_module_enabled": True})
    cap.set_current_bind("127.0.0.1", 8000, "127.0.0.1")
    assert cap.restart_required() is False
    snap = cap.snapshot()
    assert snap["bind"] == {"host": "127.0.0.1", "port": 8000, "lan": False}
    cap.set_current_bind(None)


# --- Zugang Stufe 1 -------------------------------------------------------------

def test_stage_local_blocks_other_devices(stage_local, nc_app):
    remote = _remote(nc_app)
    for path in ("/api/ping", "/api/v2/overview", "/api/v2/home-health", "/api/v2/meta/capabilities"):
        r = remote.get(path)
        assert r.status_code == 403 and r.json()["code"] == "server_module_off", path
    r = remote.post("/api/report", json=REPORT)
    assert r.status_code == 403
    # Oberfläche selbst (keine API) wird ausgeliefert, sie zeigt dann den Hinweis
    assert remote.get("/").status_code == 200


def test_stage_local_requires_session(stage_local, nc_app, session_header):
    bare = _local(nc_app)
    r = bare.get("/api/v2/overview")
    assert r.status_code == 401 and r.json()["code"] == "session_required"
    assert bare.get("/api/v2/admin/settings").status_code == 401
    assert bare.post("/api/v2/mark", json={"note": "x"}).status_code == 401
    for path in ("/api/ping", "/api/version", "/api/v2/meta/capabilities", "/api/v2/home-health"):
        assert bare.get(path).status_code == 200, path
    wrong = _local(nc_app, {"X-NC-Session": "falsch"})
    assert wrong.get("/api/v2/overview").status_code == 401
    ok = _local(nc_app, session_header)
    assert ok.get("/api/v2/overview").status_code == 200
    assert ok.get("/api/v2/admin/settings").status_code == 200
    assert ok.get("/api/v2/admin/status").json()["stage"] == "local"


def test_stage_local_agents_unavailable(stage_local, nc_app, session_header):
    c = _local(nc_app, session_header)
    r = c.post("/api/report", json=REPORT)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "server_module_required"
    assert c.get("/api/v2/agent/commands", params={"device_name": "PC"}).status_code == 409
    r = c.post("/api/v2/agent/commands", json={"device_name": "PC", "kind": "measure_now", "payload": {}})
    assert r.status_code == 409


def test_bridge_webhook_reachable_without_session(stage_local, nc_app):
    # Webhook hat ein eigenes Token: ohne Sitzung kommt die Anfrage bis zur Token-Prüfung
    r = _local(nc_app).post("/api/v2/bridge/webhook", json={})
    assert r.status_code not in (401, 403) or r.json().get("code") not in ("session_required", "server_module_off")


# --- Zugang Stufe 2 -------------------------------------------------------------

def test_stage_server_local_admin_needs_session(nc_app, session_header):
    bare = _local(nc_app)
    assert bare.get("/api/v2/overview").status_code == 200          # Lesen offen wie bisher
    r = bare.get("/api/v2/admin/settings")
    assert r.status_code == 403 and "Tray" in r.json()["detail"]
    st = bare.get("/api/v2/admin/status").json()
    assert st["local"] is True and st["session"] is False and st["stage"] == "server"
    assert _local(nc_app, session_header).get("/api/v2/admin/settings").status_code == 200


def test_stage_server_local_without_session_can_use_password(nc_app, session_header):
    _local(nc_app, session_header).put("/api/v2/admin/password", json={"password": "geheim77"})
    bare = _local(nc_app)
    assert bare.get("/api/v2/admin/settings").status_code == 401
    assert bare.get("/api/v2/admin/settings", headers={"X-Admin-Password": "geheim77"}).status_code == 200


def test_stage_server_agents_and_remote_work(clients):
    remote, _ = clients
    assert remote.post("/api/report", json=REPORT).status_code == 200
    assert remote.get("/api/v2/overview").status_code == 200


# --- Start-Token und Cookie -----------------------------------------------------

def test_launch_token_sets_cookie_once(stage_local, nc_app):
    from nc.core import session
    c = _local(nc_app)
    token = session.issue_launch_token()
    r = c.get(f"/session/start?launch_token={token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("nc_session=") and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert r.headers["cache-control"] == "no-store"
    assert c.get("/api/v2/overview").status_code == 200              # Cookie trägt die Sitzung
    # Zweite Verwendung: kein Cookie
    c2 = _local(nc_app)
    r2 = c2.get(f"/session/start?launch_token={token}", follow_redirects=False)
    assert r2.status_code == 303 and "set-cookie" not in r2.headers
    assert c2.get("/api/v2/overview").status_code == 401


def test_launch_token_expires_and_is_local_only(nc_app, monkeypatch):
    from nc.core import session
    token = session.issue_launch_token()
    r = _remote(nc_app).get(f"/session/start?launch_token={token}", follow_redirects=False)
    assert "set-cookie" not in r.headers                              # nur vom PC selbst
    token = session.issue_launch_token()
    real = time.time
    monkeypatch.setattr(session.time, "time", lambda: real() + session.LAUNCH_TTL_SECONDS + 1)
    r = _local(nc_app).get(f"/session/start?launch_token={token}", follow_redirects=False)
    assert "set-cookie" not in r.headers


def test_launch_url_and_log_redaction():
    from nc.core import logfilter, session
    url = session.launch_url("http://127.0.0.1:8000/")
    assert url.startswith("http://127.0.0.1:8000/session/start?launch_token=")
    assert "launch_token=***" in logfilter.redact('"GET ' + url.split("8000", 1)[1] + ' HTTP/1.1"')


def test_cookie_write_requires_origin(stage_local, nc_app):
    from nc.core import session
    c = _local(nc_app)
    c.cookies.set("nc_session", session.issue_session())
    r = c.post("/api/v2/mark", json={"note": "x"})
    assert r.status_code == 403 and r.json()["code"] == "origin_required"
    assert c.post("/api/v2/mark", json={"note": "x"}, headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
    assert c.post("/api/v2/mark", json={"note": "x"}, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    r = c.post("/api/v2/mark", json={"note": "x"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert c.get("/api/v2/overview").status_code == 200              # Lesen ohne Origin ok


def test_header_session_write_without_origin_ok(stage_local, nc_app, session_header):
    assert _local(nc_app, session_header).post("/api/v2/mark", json={"note": "x"}).status_code == 200


def test_session_store_keeps_latest_and_hashes(nc_db):
    from nc.core import session
    from nc.db import repo_settings
    secrets = [session.issue_session() for _ in range(session.MAX_SESSIONS + 2)]
    assert not session.is_valid(secrets[0]) and not session.is_valid(secrets[1])
    assert all(session.is_valid(s) for s in secrets[2:])
    stored = repr(repo_settings.get(session.SETTING_KEY))
    assert not any(s in stored for s in secrets)                     # nur Hashes in der DB
    session.revoke_all()
    assert not session.is_valid(secrets[-1])
    assert not session.is_valid("") and not session.is_valid(None)


def test_session_key_not_in_settings_or_export(clients):
    _, local = clients
    assert "ui_session_hashes" not in local.get("/api/v2/admin/settings").json()
    exp = local.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": True}).json()
    assert "ui_session_hashes" not in exp["nightmarecatcher_settings"]


# --- Export nur nach Bestätigung --------------------------------------------------

def test_export_secrets_need_confirmation(clients):
    _, local = clients
    local.put("/api/v2/admin/settings", json={"unifi_password": "uni-geheim", "agent_token": "tok-1"})
    plain = local.get("/api/v2/admin/settings/export").json()
    s = plain["nightmarecatcher_settings"]
    assert "unifi_password" not in s and "agent_token" not in s and "mail_password" not in s
    assert plain["secrets_included"] is False
    assert plain["secrets_omitted"] == ["agent_token", "unifi_password"]
    r = local.post("/api/v2/admin/settings/export", json={"include_secrets": True})
    assert r.status_code == 400 and r.json()["code"] == "confirm_required"
    r = local.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": "ja"})
    assert r.status_code == 400                                      # nur echtes true
    full = local.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": True}).json()
    assert full["nightmarecatcher_settings"]["unifi_password"] == "uni-geheim"
    assert full["secrets_included"] is True and full["secrets_omitted"] == []
    assert local.post("/api/v2/admin/settings/export", json={}).json()["secrets_included"] is False


def test_export_with_secrets_needs_admin(clients):
    remote, _ = clients
    r = remote.post("/api/v2/admin/settings/export", json={"include_secrets": True, "confirm": True})
    assert r.status_code == 403


def test_role_not_exported_nor_imported(clients):
    _, local = clients
    exp = local.get("/api/v2/admin/settings/export").json()
    assert "server_module_enabled" not in exp["nightmarecatcher_settings"]
    exp["nightmarecatcher_settings"]["server_module_enabled"] = False
    assert local.post("/api/v2/admin/settings/import", json=exp).json()["success"] is True
    assert local.get("/api/v2/admin/settings").json()["server_module_enabled"] is True


def test_switch_via_settings_changes_stage(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={"server_module_enabled": False})
    assert r.status_code == 200 and r.json()["server_module_enabled"] is False
    assert local.get("/api/v2/meta/capabilities").json()["stage"] == "local"
    schema = local.get("/api/v2/admin/settings/schema").json()
    spec = next(s for s in schema["settings"] if s["key"] == "server_module_enabled")
    assert spec["group"] == "server" and spec["default"] is False and schema["groups"]["server"] == "Server-Modul"


def test_session_expires_server_side(nc_db, monkeypatch):
    """Codex-Review: Ablauf nach 90 Tagen gilt auch für Header/nachgebaute Cookies."""
    from nc.core import session
    secret = session.issue_session()
    assert session.is_valid(secret)
    real = time.time
    monkeypatch.setattr(session.time, "time", lambda: real() + session.COOKIE_MAX_AGE + 1)
    assert not session.is_valid(secret)
    fresh = session.issue_session()                 # abgelaufene fallen beim Anlegen heraus
    assert session.is_valid(fresh) and not session.is_valid(secret)


def test_ipv4_mapped_loopback_counts_as_local(stage_local, nc_app, session_header):
    """Codex-Review: Dual-Stack an '::' liefert 127.0.0.1 als ::ffff:127.0.0.1."""
    from nc.core import session
    c = TestClient(nc_app, base_url="http://127.0.0.1:8000", client=("::ffff:127.0.0.1", 50000))
    token = session.issue_launch_token()
    r = c.get(f"/session/start?launch_token={token}", follow_redirects=False)
    assert r.headers.get("set-cookie", "").startswith("nc_session=")
    assert c.get("/api/v2/admin/settings").status_code == 200
    other = TestClient(nc_app, base_url="http://127.0.0.1:8000", client=("::ffff:192.168.1.50", 50000))
    assert other.get("/api/ping").status_code == 403                 # gemappte LAN-Adresse bleibt fremd
