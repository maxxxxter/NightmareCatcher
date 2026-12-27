"""Kern: Ereignisse, Settings-Schema, Registrierung, Loop-Aufsicht."""
import asyncio

import pytest


def test_emit_validates_and_notifies_listeners(nc_db):
    from nc.core import events
    from nc.db import repo_events
    seen = []

    def listener(e):
        seen.append(e)

    events.add_listener(listener)
    eid = events.emit("server", "warning", "ping_latency", "Latenz 80 ms", device_name="X", detail={"rtt_ms": 80})
    assert repo_events.get(eid)["detail"] == {"rtt_ms": 80}
    assert seen and seen[0]["id"] == eid
    events.remove_listener(listener)
    with pytest.raises(events.InvalidEvent):
        events.emit("server", "fatal", "ping_latency", "x")
    with pytest.raises(events.InvalidEvent):
        events.emit("server", "warning", "gibt_es_nicht", "x")


def test_emit_cooldown(nc_db):
    from nc.core.events import emit
    assert emit("unifi", "critical", "device_offline", "a", cooldown_key="sw1", cooldown=60, ts=1000) is not None
    assert emit("unifi", "critical", "device_offline", "a", cooldown_key="sw1", cooldown=60, ts=1001) is None
    # anderer Schlüssel oder andere Kategorie zählt getrennt
    assert emit("unifi", "critical", "device_offline", "b", cooldown_key="sw2", cooldown=60) is not None
    assert emit("unifi", "warning", "port_errors", "c", cooldown_key="sw1", cooldown=60) is not None


def test_listener_errors_do_not_break_emit(nc_db):
    from nc.core import events

    def broken(_e):
        raise RuntimeError("kaputt")

    events.add_listener(broken)
    try:
        assert events.emit("user", "info", "user_marker", "m") is not None
    finally:
        events.remove_listener(broken)


def test_categories_cover_all_toggles_and_settings():
    from ncommon.categories import AGENT_CATEGORIES, CATEGORIES, SEVERITIES
    from nc.settings.schema import BY_KEY
    for key, c in CATEGORIES.items():
        assert c["label"] and c["area"]
        if c["toggle"]:
            assert c["toggle"] in BY_KEY, f"{key}: Schalter {c['toggle']} fehlt im Settings-Schema"
    assert AGENT_CATEGORIES <= set(CATEGORIES)
    assert SEVERITIES == ("info", "warning", "critical")


def test_settings_schema_types_and_new_keys():
    from nc.settings.schema import BY_KEY, DEFAULTS, REMOVED_KEYS, coerce
    for key in ("unifi_api_key", "bridge_prom_url", "bridge_webhook_token", "notify_ntfy_topic",
                "notify_telegram_chat_id", "notify_gotify_url", "notify_webhook_url", "notify_quiet_hours_start",
                "mqtt_host", "theme", "agent_token", "lan_util_warn_pct", "lan_util_crit_pct",
                "monitor_lan_throughput"):
        assert key in BY_KEY, key
    assert not REMOVED_KEYS & set(DEFAULTS)
    assert coerce("jitter_ms_warn", "12,5") == 12.5
    assert coerce("watch_warn_ms", "100") == 100
    assert coerce("mail_enabled", "ja") is True
    for key, bad in (("watch_warn_ms", "1.5"), ("theme", "lila"), ("mail_smtp_port", 70000),
                     ("monitor_wifi", "vielleicht"), ("watch_targets", "x")):
        with pytest.raises(ValueError):
            coerce(key, bad)
    for s in BY_KEY.values():  # Defaults passen zum eigenen Typ
        if s.default not in ("", None):
            assert coerce(s.key, s.default) == s.default


def test_settings_update_is_atomic(nc_db):
    from nc.settings import store
    with pytest.raises(store.SettingsError) as exc:
        store.update({"watch_warn_ms": 150, "theme": "lila"})
    assert "theme" in exc.value.errors
    assert store.get("watch_warn_ms") == 100  # nichts übernommen
    store.update({"theme": "radler", "unbekannt": 1})
    assert store.get("theme") == "radler"


def test_removed_speedtest_keys_are_gone(nc_db):
    from nc.settings import store
    s = store.get_all()
    assert "speedtest_interval_hours" not in s and "wan_max_mbps" not in s


def test_supervise_restarts_crashed_loop(monkeypatch):
    from nc.core import registry
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("Absturz")
        raise asyncio.CancelledError

    info = registry.LoopInfo(name="t", fn=flaky, module="test")

    async def run():
        await registry.supervise(info, min_backoff=0.001, max_backoff=0.002)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    assert calls["n"] == 3 and info.restarts == 2 and "Absturz" in info.last_error


def test_contract_stubs_return_501_with_schema(nc_app, clients):
    """Jeder Vertrags-Pfad, den noch kein Paket füllt, liefert 501 mit festem Schema.

    Gefüllte Pfade (Paket-Router vorhanden) werden übersprungen, damit Pakete diesen
    Test nicht anpassen müssen."""
    import re

    from nc.api._contract import CONTRACT
    remote, _ = clients
    stubs = {(m, r.path) for r in nc_app.router.routes for m in (getattr(r, "methods", None) or ())
             if any(str(t).startswith("vertrag-") for t in (getattr(r, "tags", None) or ()))}
    checked = 0
    for method, path, package, _model, _summary in CONTRACT:
        if (method, path) not in stubs:
            continue
        r = remote.request(method, re.sub(r"\{[^}]+\}", "5", path))
        assert r.status_code == 501, path
        body = r.json()
        assert body["status"] == "not_implemented" and body["package"] == package
        checked += 1
    assert checked == len(stubs)


def test_package_router_replaces_stub(nc_db):
    """Ein Paket, das einen Vertrags-Pfad bereitstellt, verdrängt den Platzhalter."""
    from fastapi import APIRouter
    from fastapi.testclient import TestClient
    from nc.app import create_app
    from nc.core.registry import REGISTRY, register_router
    router = APIRouter()

    # Pfad aus dem Vertrag, den (noch) kein Paket füllt; sonst einen beliebigen.
    from nc.api._contract import CONTRACT
    path = "/api/v2/patterns"
    assert any(p == path for _m, p, *_ in CONTRACT)

    @router.get(path)
    def hh():
        return {"level": "ok", "text": "Gerade alles in Ordnung", "ts": 1, "version": "x"}

    register_router(router, name="test_home_health")
    try:
        app = create_app(start_loops=False, init_db=False)
        r = TestClient(app).get(path)
        assert r.status_code != 501 and "not_implemented" not in r.text
        op = app.openapi()["paths"][path]["get"]
        assert not any(t.startswith("vertrag-") for t in op.get("tags", []))
    finally:
        REGISTRY.routers.pop(f"{__name__}:test_home_health", None)


def test_all_base_loops_registered(nc_app):
    from nc.core.registry import REGISTRY
    assert {"unifi_poll", "server_ping", "mail_report", "notify_dispatch", "prune", "update_check"} <= set(REGISTRY.loops)
    assert not {"speedtest", "throughput_poll"} & set(REGISTRY.loops)


def test_app_lifespan_starts_and_stops_loops(tmp_path, monkeypatch):
    """Server startet mit echter Lifespan (DB-Init, Loops unter Aufsicht) und fährt sauber herunter."""
    from fastapi.testclient import TestClient
    from nc.app import create_app
    from nc.core.config import Config, DatabaseCfg
    from nc.core.registry import REGISTRY
    started = []

    async def fake_loop():
        started.append(1)
        await asyncio.sleep(3600)

    saved = {k: (v.fn) for k, v in REGISTRY.loops.items()}
    for info in REGISTRY.loops.values():
        info.fn = fake_loop
    try:
        app = create_app(Config(database=DatabaseCfg(path=str(tmp_path / "l.db"))), start_loops=True)
        # Frische DB = Stufe 1 (P11): nur vom PC selbst erreichbar; /api/ping braucht keine Sitzung.
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as c:
            assert c.get("/api/ping").status_code == 200
            assert c.get("/api/v2/admin/loops").status_code in (200, 401, 403)
        assert len(started) == len(REGISTRY.loops)
    finally:
        for k, fn in saved.items():
            REGISTRY.loops[k].fn = fn
