"""P17: Rollenwechsel per Kopplungscode (Konzept 2.1 Regel 3 + Regel 2).

Ein PC, der bisher allein gemessen hat, übergibt an einen Heimnetz-Server mit dem
6-stelligen Code statt eines abgetippten Agent-Tokens. Der Code wird erst beim
Wechsel eingelöst, die Prüfung lässt ihn stehen."""
import httpx
import pytest

from tests.p14.test_p14_role import local_pc  # noqa: F401 - Fixture


def _server(*, stage_server=True, pairing_open=True, claim_status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/v2/pairing/info":
            if not stage_server:
                return httpx.Response(401, json={"detail": "Sitzung"})
            return httpx.Response(200, json={"app": "NightmareCatcher", "version": "v2.1.0",
                                             "server_name": "Keller", "pairing_open": pairing_open})
        if request.url.path == "/api/v2/pairing/claim":
            if claim_status != 200:
                return httpx.Response(claim_status, json={"detail": {"code": "pairing_invalid",
                                                                     "message": "Code stimmt nicht."}})
            return httpx.Response(200, json={"agent_id": "a1", "agent_token": "tok-paired",
                                             "server_name": "Keller", "version": "v2.1.0", "config": {}})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_check_pairing_does_not_claim(local_pc):  # noqa: F811
    from nc.api.role import check_pairing
    seen = []
    r = check_pairing("192.168.1.10:8000", "123 456", client=_server(seen=seen))
    assert r["ok"] and "Keller" in r["message"]
    assert all(path != "/api/v2/pairing/claim" for _, path, _ in seen)


@pytest.mark.parametrize("kw,needle", [
    ({"stage_server": False}, "ohne Server-Modul"),
    ({"pairing_open": False}, "kein Kopplungscode offen"),
])
def test_check_pairing_explains(local_pc, kw, needle):  # noqa: F811
    from nc.api.role import check_pairing
    r = check_pairing("192.168.1.10:8000", "123456", client=_server(**kw))
    assert not r["ok"] and needle in r["message"]


def test_check_pairing_needs_six_digits(local_pc):  # noqa: F811
    from nc.api.role import check_pairing
    assert "6 Ziffern" in check_pairing("192.168.1.10:8000", "12")["message"]


def test_claim_with_code_returns_token_and_sends_identity(local_pc):  # noqa: F811
    from nc.api.role import claim_with_code
    seen = []
    token, name = claim_with_code("192.168.1.10:8000", "123-456", client=_server(seen=seen))
    assert (token, name) == ("tok-paired", "Keller")
    body = next(c for m, p, c in seen if p == "/api/v2/pairing/claim")
    assert b'"code":"123456"' in body.replace(b" ", b"") and b"device_id" in body


def test_claim_with_wrong_code(local_pc):  # noqa: F811
    from nc.api.role import claim_with_code
    from nc.core import role
    with pytest.raises(role.RoleError, match="Code stimmt nicht"):
        claim_with_code("192.168.1.10:8000", "000000", client=_server(claim_status=401))


def test_role_api_with_pairing_code(local_pc, clients, monkeypatch):  # noqa: F811
    from nc.api import role as role_api
    calls = []

    def fake_claim(url, code, client=None):
        calls.append((url, code))
        return "tok-paired", "Keller"
    monkeypatch.setattr(role_api, "claim_with_code", fake_claim)
    monkeypatch.setattr(role_api, "check_pairing", lambda url, code, client=None: {"ok": True})
    _, local = clients
    r = local.post("/api/v2/role/agent", json={"server_url": "192.168.1.10:8000", "pairing_code": "123456"})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "agent" and r.json()["upstream"] == {
        "url": "http://192.168.1.10:8000", "name": "Keller", "token_set": True}
    assert calls == [("192.168.1.10:8000", "123456")]
    from nc.core import role
    assert role.upstream()["agent_token"] == "tok-paired"
    assert "tok-paired" not in r.text


def test_role_api_pairing_code_refused_on_server_without_claim(clients, monkeypatch):
    """Stufe 2: Abgelehnt, bevor der Code am anderen Server verbraucht wird."""
    from nc.api import role as role_api
    monkeypatch.setattr(role_api, "claim_with_code", lambda *a, **k: pytest.fail("Code darf nicht eingelöst werden"))
    _, local = clients
    r = local.post("/api/v2/role/agent", json={"server_url": "192.168.1.10:8000", "pairing_code": "123456"})
    assert r.status_code == 409


def test_role_api_pairing_code_checks_first(local_pc, clients, monkeypatch):  # noqa: F811
    """Ziel ohne Server-Modul: klare Meldung, kein Einlöseversuch."""
    from nc.api import role as role_api
    monkeypatch.setattr(role_api, "check_pairing", lambda url, code, client=None: {
        "ok": False, "message": "Dort läuft NightmareCatcher ohne Server-Modul."})
    monkeypatch.setattr(role_api, "claim_with_code", lambda *a, **k: pytest.fail("kein Einlösen"))
    _, local = clients
    r = local.post("/api/v2/role/agent", json={"server_url": "192.168.1.10:8000", "pairing_code": "123456"})
    assert r.status_code == 409 and "ohne Server-Modul" in r.json()["detail"]["message"]


def test_discover_endpoint(local_pc, clients, monkeypatch):  # noqa: F811
    import ncommon.discovery as disc
    monkeypatch.setattr(disc, "discover", lambda timeout=3.0: [
        {"name": "KELLER", "url": "http://192.168.1.10:8000", "addresses": ["192.168.1.10"], "version": "v2.1.0",
         "port": 8000}])
    _, local = clients
    r = local.get("/api/v2/role/discover")
    assert r.status_code == 200 and r.json() == [{"name": "KELLER", "url": "http://192.168.1.10:8000",
                                                  "version": "v2.1.0"}]


def test_discover_empty_on_server(clients, monkeypatch):
    import ncommon.discovery as disc
    monkeypatch.setattr(disc, "discover", lambda timeout=3.0: pytest.fail("Server sucht nicht"))
    _, local = clients
    assert local.get("/api/v2/role/discover").json() == []


# ------------------------------------------------------------------ Regel 1: Hinweis „Server gefunden“

def test_found_servers_only_in_local_standalone(local_pc):  # noqa: F811
    from nc.collectors import mdns
    from nc.core import role
    mdns.reset()
    mdns.remember_found([{"name": "KELLER", "url": "http://192.168.1.10:8000", "version": "v2.1.0", "port": 8000}])
    assert mdns.found_servers() == [{"name": "KELLER", "url": "http://192.168.1.10:8000", "version": "v2.1.0"}]
    role.switch_to_agent("192.168.1.10:8000", "tok")
    assert mdns.found_servers() == [], "als Agent kein Hinweis"
    role.switch_to_standalone()
    assert mdns.found_servers()
    mdns.reset()


def test_found_servers_empty_on_server(nc_db):
    from nc.collectors import mdns
    mdns.remember_found([{"name": "X", "url": "http://192.168.1.10:8000"}])
    assert mdns.found_servers() == []
    mdns.reset()


def test_capabilities_carry_found_servers(local_pc, clients):  # noqa: F811
    from nc.collectors import mdns
    mdns.reset()
    _, local = clients
    assert local.get("/api/v2/meta/capabilities").json()["network_servers"] == []
    mdns.remember_found([{"name": "KELLER", "url": "http://192.168.1.10:8000"}])
    caps = local.get("/api/v2/meta/capabilities").json()
    assert caps["network_servers"] == [{"name": "KELLER", "url": "http://192.168.1.10:8000", "version": ""}]
    from nc.core import role
    assert role.current() == "standalone", "nur Hinweis, kein Umschalten"
    mdns.reset()


def test_discovery_loop_searches_only_locally(local_pc, monkeypatch):  # noqa: F811
    import asyncio

    import ncommon.discovery as disc
    from nc.collectors import mdns
    calls = []
    monkeypatch.setattr(disc, "discover", lambda timeout=3.0: calls.append(1) or [
        {"name": "KELLER", "url": "http://192.168.1.10:8000"}])
    monkeypatch.setattr(mdns, "DISCOVERY_FIRST_DELAY_S", 0)
    monkeypatch.setattr(mdns, "_zeroconf_available", lambda: True)
    mdns.reset()

    async def run():
        task = asyncio.create_task(mdns.discovery_loop())
        await asyncio.sleep(0.3)
        task.cancel()
    asyncio.run(run())
    assert calls and mdns.found_servers()[0]["name"] == "KELLER"
    mdns.reset()
