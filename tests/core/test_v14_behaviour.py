"""Verhalten aus v1.4, umgezogen auf die 2.0-Struktur (muss unverändert grün bleiben)."""
import asyncio
import time

import pytest


# --- Einstellungs-Schutz ---------------------------------------------------

def test_unmodified_values_follow_recommendation(nc_db):
    from nc.core.config import Config
    from nc.db import repo_settings
    from nc.settings import store
    repo_settings.set("jitter_ms_warn", 15.0)  # alter Wert, nie manuell geändert
    store.seed_from_bootstrap(Config())
    from nc.settings.schema import DEFAULTS
    assert store.get("jitter_ms_warn") == DEFAULTS["jitter_ms_warn"]


def test_manual_change_survives_update(nc_db):
    from nc.core.config import Config
    from nc.settings import store
    store.update({"jitter_ms_warn": 25.0})
    store.seed_from_bootstrap(Config())  # simuliertes App-Update
    assert store.get("jitter_ms_warn") == 25.0


def test_empty_input_does_not_wipe_value(nc_db):
    from nc.settings import store
    store.update({"ping_target_local": "192.168.0.1"})
    store.update({"ping_target_local": ""})
    assert store.get("ping_target_local") == "192.168.0.1"


def test_empty_password_keeps_existing(nc_db):
    from nc.settings import store
    store.update({"unifi_password": "geheim"})
    store.update({"unifi_password": ""})
    assert store.get_all(mask_secrets=False)["unifi_password"] == "geheim"
    assert store.get_all(mask_secrets=True)["unifi_password"] is True


def test_cache_invalidated_on_update(nc_db):
    from nc.settings import store
    _ = store.get_all()
    store.update({"watch_warn_ms": 999})
    assert store.get("watch_warn_ms") == 999


# --- Ping-Historie ---------------------------------------------------------

def test_ping_history_buckets_and_loss(nc_db):
    from nc.db import repo_ping
    base = 1_000_000.0
    for i in range(20):
        repo_ping.insert(base + i, {"Gateway": None if i % 5 == 0 else float(i)})
    points = repo_ping.history("Gateway", base - 1, max_points=4)
    assert 1 <= len(points) <= 4
    assert any(p["loss_percent"] > 0 for p in points)


def test_ping_history_empty(nc_db):
    from nc.db import repo_ping
    assert repo_ping.history("Gateway", 0) == []


# --- Bewertung / Stockwerke -------------------------------------------------

def test_grade_thresholds():
    from nc.core.grading import grade
    assert grade(5, 10, 50) == "ok"
    assert grade(20, 10, 50) == "warning"
    assert grade(60, 10, 50) == "critical"
    assert grade(None, 10, 50) == "unknown"


def test_guess_floor():
    from ncommon.floors import guess_floor
    assert guess_floor("Switch EG") == "EG"
    assert guess_floor("AP 1.OG") == "1.OG"
    assert guess_floor("Switch Büro") == "2.OG"
    assert guess_floor("Keller-Switch") == "Keller"
    assert guess_floor("namenloses Gerät") is None


# --- Mail-Bericht ----------------------------------------------------------

def test_mail_report_lists_devices():
    from nc.notify import mailer
    events = [
        {"ts": 1000, "severity": "critical", "category": "packet_loss",
         "device_name": "PC-Büro", "floor": "1.OG", "message": "Verlust 30%"},
        {"ts": 1001, "severity": "warning", "category": "jitter",
         "device_name": "PC-Büro", "floor": "1.OG", "message": "Jitter hoch"},
    ]
    subject, body = mailer.build_report(events, 900, 1100)
    assert "PC-Büro" in body and "2" in subject and "Paketverlust" in body


def test_mail_report_empty():
    from nc.notify import mailer
    subject, _ = mailer.build_report([], 0, 100)
    assert "keine" in subject.lower() and "NightmareCatcher" in subject


# --- Geräte-Wächter, Roaming, Heatmap ---------------------------------------

def test_watch_targets_built_from_settings(nc_db):
    from nc.collectors.ping import check_targets
    from nc.settings import store
    s = dict(store.get_all(mask_secrets=False))
    s["watch_targets"] = [
        {"name": "IPTV-Box", "host": "192.168.1.60", "port": None},
        {"name": "NAS", "host": "192.168.1.10", "port": 8080},
        {"name": "", "host": "", "port": None},
        {"name": "Kaputt", "host": "1.2.3.4", "port": "abc"},
    ]
    targets = check_targets(s)
    labels = [t["label"] for t in targets]
    assert labels[:2] == ["Gateway", "Internet"] and len(targets) == 5
    assert next(t for t in targets if t["label"] == "NAS")["kind"] == "tcp"
    kaputt = next(t for t in targets if t["label"] == "Kaputt")
    assert kaputt["kind"] == "ping" and kaputt["port"] is None


def test_tcp_check_reachable_and_unreachable():
    import socket
    import threading
    from ncommon.ping import tcp_check
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    threading.Thread(target=lambda: srv.accept(), daemon=True).start()
    try:
        rtt = tcp_check("127.0.0.1", port)
        assert rtt is not None and rtt >= 0
    finally:
        srv.close()
    assert tcp_check("127.0.0.1", 1) is None


def test_roaming_pingpong_detection(nc_db):
    from nc.collectors import unifi_legacy
    from nc.db import repo_events
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    names = {"ap-a": "AP EG", "ap-b": "AP 1.OG"}

    def on(ap):
        return [{"mac": "cc:dd", "ap_mac": ap, "is_wired": False, "hostname": "Notebook"}]

    now = 1000.0
    unifi_legacy.check_roaming(on("ap-a"), names, s, now)
    for i in range(1, 5):
        unifi_legacy.check_roaming(on("ap-b" if i % 2 else "ap-a"), names, s, now + i * 60)
    roams = [e for e in repo_events.since(0) if e["category"] == "wifi_roaming"]
    assert any(e["severity"] == "warning" and "Ping-Pong" in e["message"] for e in roams)
    assert any("AP EG" in e["message"] for e in roams)


def test_heatmap_aggregation(nc_db):
    from nc.api.dashboard import heatmap
    from nc.core.events import emit
    now = time.time()
    emit("server", "warning", "ping_latency", "w1", device_name="X", ts=now - 60)
    emit("server", "critical", "ping_timeout", "c1", device_name="X", ts=now - 120)
    emit("user", "info", "user_marker", "marker", device_name="X", ts=now - 180)
    result = heatmap(days=1)
    assert result["total"] == 2 and result["max"] >= 1
    assert sum(v for row in result["cells"] for v in row) == 2


def test_version_compare():
    from ncommon.version import version_tuple
    assert version_tuple("v1.3.0") == (1, 3, 0)
    assert version_tuple("v1.10.0") > version_tuple("v1.9.9")
    assert version_tuple("v2.0.0-dev") == (2, 0, 0)
    assert version_tuple("unsinn") == (0,)


# --- Zugangsschutz -----------------------------------------------------------

def test_settings_locked_remotely_without_password(clients):
    remote, local = clients
    assert remote.get("/api/settings").status_code == 403
    assert remote.get("/api/settings/export").status_code == 403
    assert remote.get("/api/v2/admin/settings").status_code == 403
    assert local.get("/api/settings").status_code == 200
    assert remote.get("/api/ping").status_code == 200
    assert remote.post("/api/report", json={"device_name": "PC", "floor": "EG", "ts": 1.0}).status_code == 200


def test_admin_password_unlocks_remote_access(clients, nc_db):
    from urllib.parse import quote
    from nc.db import repo_settings
    remote, local = clients
    assert local.put("/api/admin/password", json={"password": "kurz"}).json()["success"] is False
    assert local.put("/api/admin/password", json={"password": "geheim-ü1"}).json()["success"] is True
    assert remote.get("/api/settings").status_code == 401
    assert remote.get("/api/settings", headers={"X-Admin-Password": "falsch"}).status_code == 401
    assert remote.get("/api/settings", headers={"X-Admin-Password": quote("geheim-ü1")}).status_code == 200
    assert "geheim" not in str(repo_settings.get("admin_password_hash"))


def test_unifi_test_never_sends_saved_password_to_other_url(clients, monkeypatch):
    from nc.api import admin
    from nc.settings import store
    store.update({"unifi_controller_url": "https://192.168.1.1", "unifi_username": "ro",
                  "unifi_password": "topsecret"})
    used = []

    class FakeClient:
        def __init__(self, url, user, password, **kw):
            used.append((url, password))

        async def get_devices(self):
            return []

        async def close(self):
            pass

    monkeypatch.setattr(admin, "UnifiClient", FakeClient)
    monkeypatch.setattr(admin, "_last_unifi_test_ts", 0)
    _, local = clients
    r = local.post("/api/settings/unifi/test", json={"unifi_controller_url": "https://evil.example"}).json()
    assert r["success"] is False and used == []
    admin._last_unifi_test_ts = 0
    r = local.post("/api/v2/admin/test/unifi", json={"unifi_controller_url": "https://192.168.1.1/"}).json()
    assert r["success"] is True and used == [("https://192.168.1.1/", "topsecret")]


def test_mail_test_never_sends_saved_password_to_other_host(clients, monkeypatch):
    from nc.notify import mailer
    from nc.settings import store
    store.update({"mail_smtp_host": "smtp.example.org", "mail_username": "me",
                  "mail_password": "mailsecret", "mail_to": "me@example.org"})
    seen = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, subject, body: seen.append(s["mail_password"]))
    _, local = clients
    local.post("/api/settings/mail/test", json={"mail_smtp_host": "smtp.evil.example"})
    local.post("/api/v2/admin/test/mail", json={})
    assert seen == ["", "mailsecret"]


# --- Datenbank ---------------------------------------------------------------

def test_old_snapshot_table_is_migrated(tmp_path):
    import json
    import sqlite3
    from nc import db
    from nc.db import repo_unifi
    path = tmp_path / "alt.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE unifi_snapshots (id INTEGER PRIMARY KEY, ts REAL, device_mac TEXT, "
                 "device_name TEXT, device_type TEXT, state INTEGER, raw_json TEXT)")
    for ts, name in ((1.0, "Switch alt"), (2.0, "Switch 1.OG")):
        conn.execute("INSERT INTO unifi_snapshots (ts, device_mac, device_name, device_type, state, raw_json) "
                     "VALUES (?, 'aa', ?, 'usw', 1, ?)", (ts, name, json.dumps({"model": "US8", "ip": "10.0.0.2"})))
    conn.commit()
    conn.close()
    db.init(str(path))
    devices = repo_unifi.latest_devices()
    assert len(devices) == 1 and devices[0]["device_name"] == "Switch 1.OG"
    assert devices[0]["model"] == "US8" and devices[0]["ip"] == "10.0.0.2"
    assert repo_unifi.latest_names() == {"aa": "Switch 1.OG"}
    tables = {r[0] for r in db.connection().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "unifi_snapshots" not in tables
    db.close()


def test_unifi_device_upsert_keeps_one_row(nc_db):
    from nc.db import repo_unifi
    for ts in (1.0, 2.0, 3.0):
        repo_unifi.upsert_device(ts, "aa", "AP EG", "uap", 1, {"num_sta": int(ts)})
    devices = repo_unifi.latest_devices()
    assert len(devices) == 1 and devices[0]["ts"] == 3.0 and devices[0]["num_sta"] == 3


def test_instant_alert_includes_backfilled_agent_events(nc_db, monkeypatch):
    """Nachgelieferte Agent-Meldungen mit altem Zeitstempel lösen trotzdem den Sofort-Alarm aus."""
    from nc.core.events import emit
    from nc.notify import mail_legacy, mailer
    from nc.settings import store
    store.update({"mail_enabled": True, "mail_instant_alerts": True, "mail_smtp_host": "smtp.example.invalid"})
    sent: list[str] = []
    monkeypatch.setattr(mailer, "send_mail", lambda s, subject, body: sent.append(body))
    calls = {"n": 0}

    async def fake_sleep(_seconds):
        calls["n"] += 1
        if calls["n"] == 1:
            emit("agent", "critical", "disconnect", "Diagnose-Server 120 s nicht erreichbar",
                 device_name="Notebook", ts=time.time() - 600)
        elif calls["n"] > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(mail_legacy.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(mail_legacy.instant_alert_loop())
    assert len(sent) == 1 and "nicht erreichbar" in sent[0]
