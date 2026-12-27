"""DNS-Rebinding/CSRF gegen die Lokal-Ausnahme und Clickjacking-Header."""
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("host", ["localhost", "localhost:8000", "127.0.0.1", "127.0.0.1:1234", "[::1]",
                                  "[::1]:8000", "LOCALHOST:80"])
def test_local_host_header_accepted(nc_app, host, session_header):
    c = TestClient(nc_app, client=("127.0.0.1", 50000), headers=session_header)
    assert c.get("/api/v2/admin/settings", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "testserver", "192.168.1.10:8000",
                                  "localhost.evil.example", "127.0.0.1.nip.io"])
def test_rebinding_host_is_not_local(nc_app, host):
    c = TestClient(nc_app, client=("127.0.0.1", 50000))
    r = c.get("/api/v2/admin/settings", headers={"Host": host})
    assert r.status_code == 403
    assert c.get("/api/v2/admin/status", headers={"Host": host}).json()["local"] is False


def test_host_name_parser():
    from nc.core.auth import host_name
    assert host_name("[::1]:8000") == "::1"
    assert host_name("localhost:8000") == "localhost"
    assert host_name("::1") == "::1"
    assert host_name("") == ""


def test_cross_origin_write_rejected(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={"poll_interval_seconds": 30},
                  headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and "fremden Webseite" in r.json()["detail"]
    r = local.post("/api/v2/mark", json={"note": "x"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert local.put("/api/v2/admin/settings", json={}, headers={"Origin": "null"}).status_code == 403


def test_same_origin_write_allowed(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={}, headers={"Origin": "http://127.0.0.1:8000",
                                                               "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200
    # GET mit fremdem Origin bleibt erlaubt (nur schreibende Methoden werden geprüft)
    assert local.get("/api/ping", headers={"Origin": "http://evil.example"}).status_code == 200


def test_agent_without_origin_unaffected(clients):
    remote, _ = clients
    body = {"device_name": "PC", "floor": "EG", "ts": 0, "measurements": [], "events": []}
    assert remote.post("/api/report", json=body).status_code == 200


def test_origin_helper_default_ports_and_forwarded_host():
    from nc.core.security import origin_allowed
    assert origin_allowed("http://nas:80", "nas")
    assert origin_allowed("https://nc.home", "nc.home:443", scheme="https")
    assert origin_allowed("https://nc.home", "127.0.0.1:8000", forwarded_host="nc.home")
    assert not origin_allowed("http://nas:8001", "nas:8000")
    assert not origin_allowed("nonsense", "nas")


def test_frame_headers_on_all_responses(clients):
    remote, local = clients
    for r in (remote.get("/"), remote.get("/api/ping"), remote.get("/api/v2/admin/settings"),
              local.put("/api/v2/admin/settings", json={}, headers={"Origin": "http://evil.example"})):
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
