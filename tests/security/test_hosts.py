"""Ping-/Traceroute-Ziele: keine Optionen einschleusen (Einstellungen und ncommon.ping)."""
import pytest


@pytest.mark.parametrize("key", ["ping_target_local", "ping_target_internet"])
@pytest.mark.parametrize("bad", ["-f", "--help", "1.1.1.1 -s 65000", "a;b", "a..b"])
def test_ping_targets_reject_options(nc_db, key, bad):
    from nc.settings import store
    from nc.settings.store import SettingsError
    with pytest.raises(SettingsError) as e:
        store.update({key: bad})
    assert key in e.value.errors


def test_ping_targets_accept_hosts(nc_db):
    from nc.settings import store
    store.update({"ping_target_local": "fritz.box", "ping_target_internet": "2606:4700:4700::1111"})
    assert store.get("ping_target_local") == "fritz.box"


def test_watch_targets_validated(nc_db):
    from nc.settings import store
    from nc.settings.store import SettingsError
    with pytest.raises(SettingsError) as e:
        store.update({"watch_targets": [{"name": "Box", "host": "-c 99999 x", "port": None}]})
    assert "Box" in e.value.errors["watch_targets"]
    store.update({"watch_targets": [{"name": "Box", "host": "192.168.1.60", "port": None},
                                    {"name": "leer", "host": "", "port": None}]})


def test_settings_api_returns_422_for_bad_host(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={"ping_target_local": "-w 1"})
    assert r.status_code in (400, 422)


def test_ping_rejects_dash_hosts_without_subprocess(monkeypatch):
    from ncommon import ping

    def boom(*a, **k):
        raise AssertionError("subprocess darf nicht laufen")
    monkeypatch.setattr(ping.subprocess, "run", boom)
    assert ping.ping_once("-f") is None
    assert ping.ping_host("--help", count=2)["received"] == 0
    assert "ungültiges Ziel" in ping.traceroute("-w 1")
    assert ping.ping_once("a b") is None


def test_shared_target_rule_matches_agent():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
    import tracer
    from ncommon.hosts import is_valid_target
    assert tracer.is_valid_target is is_valid_target
