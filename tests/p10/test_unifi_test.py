"""P10-A2: POST /api/v2/admin/test/unifi prüft alte API und API-Key getrennt (Attrappen, kein Netz)."""
import pytest


@pytest.fixture()
def fakes(clients, monkeypatch):
    from nc.api import admin
    calls = {"legacy": [], "integration": []}
    behaviour = {"legacy": 3, "integration": 5}    # Zahl = Geräte, Exception = Fehler

    def make(kind):
        class Fake:
            def __init__(self, url, *args, **kw):
                calls[kind].append((url, args[-1] if kind == "legacy" else args[0]))

            async def get_devices(self):
                b = behaviour[kind]
                if isinstance(b, Exception):
                    raise b
                return [{}] * b

            async def close(self):
                pass
        return Fake

    monkeypatch.setattr(admin, "UnifiClient", make("legacy"))
    monkeypatch.setattr(admin, "IntegrationClient", make("integration"))
    monkeypatch.setattr(admin, "_last_unifi_test_ts", 0)
    return admin, calls, behaviour


def test_both_parts_reported_separately(fakes, clients):
    from nc.settings import store
    admin, calls, behaviour = fakes
    _, local = clients
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_username": "ro",
                  "unifi_password": "pw", "unifi_api_key": "key-123"})
    r = local.post("/api/v2/admin/test/unifi", json={}).json()
    assert r["success"] is True
    assert r["legacy"]["success"] is True and "3 Gerät" in r["legacy"]["message"]
    assert r["integration"]["success"] is True and "5 Gerät" in r["integration"]["message"]
    assert calls["integration"] == [("https://192.168.1.1", "key-123")]

    from nc.unifi.integration import IntegrationError
    behaviour["integration"] = IntegrationError("API-Key abgelehnt (HTTP 401)")
    admin._last_unifi_test_ts = 0
    r = local.post("/api/v2/admin/test/unifi", json={}).json()
    assert r["success"] is False and r["legacy"]["success"] is True
    assert r["integration"]["success"] is False and "401" in r["integration"]["message"]
    assert "Alte API" in r["message"] and "API-Key" in r["message"]


def test_api_key_only_and_no_key(fakes, clients):
    from nc.settings import store
    admin, calls, _ = fakes
    _, local = clients
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_api_key": "key-123"})
    r = local.post("/api/v2/admin/test/unifi", json={}).json()
    assert r["success"] is True and r["legacy"]["skipped"] is True and r["integration"]["success"] is True
    assert calls["legacy"] == []
    # ohne Key: nur alte API, Integration übersprungen
    store.update({"unifi_username": "ro", "unifi_password": "pw"})
    from nc.settings import store as st
    st.clear_secrets(["unifi_api_key"])
    admin._last_unifi_test_ts = 0
    r = local.post("/api/v2/admin/test/unifi", json={}).json()
    assert r["success"] is True and r["integration"]["skipped"] is True and len(calls["integration"]) == 1


def test_saved_key_never_sent_to_other_controller(fakes, clients):
    from nc.settings import store
    _, calls, _ = fakes
    _, local = clients
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_api_key": "key-123"})
    r = local.post("/api/v2/admin/test/unifi", json={"unifi_controller_url": "https://evil.example"}).json()
    assert r["success"] is False and calls["integration"] == [] and calls["legacy"] == []
    assert r["integration"]["skipped"] is True


def test_saved_secrets_not_used_when_verify_ssl_switched_off(fakes, clients):
    from nc.settings import store
    admin, calls, _ = fakes
    _, local = clients
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_username": "ro", "unifi_password": "pw",
                  "unifi_api_key": "key-123", "unifi_verify_ssl": True})
    r = local.post("/api/v2/admin/test/unifi", json={"unifi_verify_ssl": False}).json()
    assert calls["legacy"] == [] and calls["integration"] == []
    assert r["legacy"]["skipped"] and r["integration"]["skipped"]
    # gleiche Einstellung (oder strenger) nutzt die gespeicherten Geheimnisse weiter
    admin._last_unifi_test_ts = 0
    local.post("/api/v2/admin/test/unifi", json={"unifi_verify_ssl": "true"})
    assert calls["integration"] == [("https://192.168.1.1", "key-123")]


def test_saved_secrets_used_when_verify_ssl_switched_on(fakes, clients):
    from nc.settings import store
    _, calls, _ = fakes
    _, local = clients
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_api_key": "key-123",
                  "unifi_verify_ssl": False})
    local.post("/api/v2/admin/test/unifi", json={"unifi_verify_ssl": True})
    assert calls["integration"] == [("https://192.168.1.1", "key-123")]
