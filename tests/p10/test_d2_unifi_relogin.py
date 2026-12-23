"""P10-D2: 401/403 auf Daten-GETs löst höchstens einen Login je Minute aus."""
import asyncio

import httpx
import pytest

from nc.unifi import client as client_mod
from nc.unifi.client import UnifiClient


class Ctrl:
    def __init__(self):
        self.logins = 0
        self.status = {}          # Pfad -> Status für Daten-GETs
        self.after_login = {}     # Pfad -> Status nach frischem Login

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/api/auth/login":
            self.logins += 1
            for k, v in self.after_login.items():
                self.status[k] = v
            return httpx.Response(200, headers={"x-csrf-token": "t"}, json={})
        code = self.status.get(path, 200)
        if code != 200:
            return httpx.Response(code, json={})
        return httpx.Response(200, json={"data": [{"path": path}]})


def _client(ctrl):
    c = UnifiClient("https://udm.local", "ro", "pw")
    c._client = httpx.AsyncClient(transport=httpx.MockTransport(ctrl.handler))
    return c


DEV = "/proxy/network/api/s/default/stat/device"
ALARM = "/proxy/network/api/s/default/list/alarm"


def run(coro):
    return asyncio.run(coro)


def test_expired_session_relogs_once():
    ctrl = Ctrl()
    c = _client(ctrl)

    async def go():
        await c.get_devices()                    # erster Login
        ctrl.status[DEV] = 401
        ctrl.after_login = {DEV: 200}
        assert await c.get_devices() == [{"path": DEV}]
    run(go())
    assert ctrl.logins == 2


def test_parallel_401_cause_single_login():
    ctrl = Ctrl()
    c = _client(ctrl)

    async def go():
        await c.get_devices()
        for p in (DEV, "/proxy/network/api/s/default/stat/sta", "/proxy/network/api/s/default/stat/health"):
            ctrl.status[p] = 401
            ctrl.after_login[p] = 200
        await asyncio.gather(c.get_devices(), c.get_clients(), c.get_health())
    run(go())
    assert ctrl.logins == 2


def test_relogin_rate_limited_to_one_per_minute(monkeypatch):
    ctrl = Ctrl()
    c = _client(ctrl)
    clock = [1000.0]
    monkeypatch.setattr(client_mod.time, "time", lambda: clock[0])

    async def go():
        await c.get_devices()
        ctrl.status[DEV] = 401            # bleibt 401, auch nach Login
        for _ in range(5):
            with pytest.raises(httpx.HTTPStatusError):
                await c.get_devices()
            clock[0] += 10
        assert ctrl.logins == 2           # erster Login + ein Re-Login
        clock[0] += 60
        with pytest.raises(httpx.HTTPStatusError):
            await c.get_devices()
        assert ctrl.logins == 3
    run(go())


def test_permanent_403_endpoint_gets_no_more_logins(monkeypatch):
    ctrl = Ctrl()
    c = _client(ctrl)
    clock = [1000.0]
    monkeypatch.setattr(client_mod.time, "time", lambda: clock[0])

    async def go():
        await c.get_devices()
        ctrl.status[ALARM] = 403
        for _ in range(10):
            with pytest.raises(httpx.HTTPStatusError):
                await c.get_alarms()
            clock[0] += 120               # weit über dem Mindestabstand
        assert ctrl.logins == 2           # nur der eine Versuch, der das 403 bestätigt
        assert await c.get_devices() == [{"path": DEV}]
    run(go())
