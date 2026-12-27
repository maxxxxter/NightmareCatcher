"""P16: Start-Adresse für Tray/Fenster (POST /session/launch), Dienst-Status, Autostart im Dienst."""
import threading

from fastapi.testclient import TestClient

from nc.core import runtime
from nc.launch import uikey


def _local(app, **kw):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), **kw)


def _with_key(tmp_path, mode="service"):
    key = uikey.ensure_key(tmp_path)
    runtime.configure(mode, tmp_path, uikey.key_hash(key))
    return key


def test_launch_returns_working_start_url(nc_app, tmp_path, stage_local):
    key = _with_key(tmp_path)
    c = _local(nc_app)
    r = c.post("/session/launch", headers={uikey.HEADER: key})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    url = r.json()["launch_url"]
    assert url.startswith("http://127.0.0.1:8000/session/start?launch_token=")
    # Start-Adresse ergibt eine Sitzung; ohne sie verweigert Stufe 1 die API.
    assert c.get("/api/v2/admin/settings").status_code == 401
    r2 = c.get(url.replace("http://127.0.0.1:8000", ""), follow_redirects=False)
    assert r2.status_code == 303 and "nc_session=" in r2.headers["set-cookie"]
    assert c.get("/api/v2/admin/settings").status_code == 200


def test_launch_rejections(nc_app, tmp_path):
    c = _local(nc_app)
    assert c.post("/session/launch", headers={uikey.HEADER: "x" * 40}).status_code == 403   # kein Schlüssel gesetzt
    key = _with_key(tmp_path)
    assert c.post("/session/launch").status_code == 403
    assert c.post("/session/launch", headers={uikey.HEADER: key + "x"}).status_code == 403
    # Browser schicken bei POST immer Origin mit: so kommt keine Webseite an ein Token.
    r = c.post("/session/launch", headers={uikey.HEADER: key, "Origin": "http://127.0.0.1:8000"})
    assert r.status_code == 403
    remote = TestClient(nc_app, client=("192.168.1.50", 50000))
    assert remote.post("/session/launch", headers={uikey.HEADER: key}).status_code == 403


def test_key_is_stable_across_restarts(tmp_path):
    k1 = uikey.ensure_key(tmp_path)
    assert uikey.ensure_key(tmp_path) == k1 and len(k1) >= 32
    uikey.write_runtime(tmp_path, 8123, "service", "2.1.0")
    info = uikey.read_runtime(tmp_path)
    assert info["port"] == 8123 and info["mode"] == "service"
    uikey.clear_runtime(tmp_path)
    assert uikey.read_runtime(tmp_path) is None


def test_service_status_and_install(clients, tmp_path):
    remote, local = clients
    r = local.get("/api/v2/admin/service")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "desktop" and body["install_available"] is False
    assert body["service"]["installed"] is False             # Linux: kein Dienst
    assert local.post("/api/v2/admin/service/install").status_code == 409

    called = threading.Event()
    runtime.set_install_handler(called.set)
    assert local.get("/api/v2/admin/service").json()["install_available"] is True
    assert remote.post("/api/v2/admin/service/install").status_code == 403   # nur am PC selbst
    r = local.post("/api/v2/admin/service/install")
    assert r.status_code == 202 and r.json()["status"] == "started"
    assert called.wait(3)


def test_autostart_in_service_mode(clients, tmp_path):
    _, local = clients
    _with_key(tmp_path, mode="service")
    r = local.get("/api/v2/admin/autostart").json()
    assert r["service"] is True and r["supported"] is False and r["enabled"] is True
    assert local.put("/api/v2/admin/autostart", json={"enabled": False}).json()["enabled"] is True
