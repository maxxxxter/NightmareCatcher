"""Einstellungen (über ncommon.settings_store), Zwischenspeicher-Migration,
Token-Werte des Fensters und Anzeige-Aufbereitung."""
import json
import sqlite3
from pathlib import Path

import status_view
import theme
from outbox import Outbox

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- Einstellungen

def test_yaml_import_on_first_start(agent_settings_tmp, tmp_path):
    s_mod = agent_settings_tmp
    (tmp_path / "config.yaml").write_text(
        "agent:\n  device_name: PC-Test\n  floor: 1.OG\n  agent_token: abc\n"
        "targets:\n  gateway: 10.0.0.1\n  internet: [1.1.1.1]\n",
        encoding="utf-8",
    )
    s_mod.init()
    s = s_mod.load()
    assert s["device_name"] == "PC-Test" and s["floor"] == "1.OG"
    assert s["gateway"] == "10.0.0.1" and s["internet"] == "1.1.1.1"
    assert s["agent_token"] == "abc"
    assert not (tmp_path / "config.yaml").exists()
    assert (tmp_path / "config.yaml.imported.bak").exists()


def test_empty_input_does_not_overwrite(agent_settings_tmp):
    s_mod = agent_settings_tmp
    s_mod.init()
    s_mod.save({"gateway": "10.1.1.1"})
    s_mod.save({"gateway": "", "report_interval_seconds": None})
    s = s_mod.load()
    assert s["gateway"] == "10.1.1.1"
    assert s["report_interval_seconds"] == s_mod.DEFAULTS["report_interval_seconds"]


def test_token_kept_on_empty_field_and_clearable(agent_settings_tmp):
    s_mod = agent_settings_tmp
    s_mod.init()
    s_mod.save({"agent_token": "geheim"})
    s_mod.save({"agent_token": "", "floor": "1.OG"})
    assert s_mod.load()["agent_token"] == "geheim"
    assert s_mod.to_agent_cfg(s_mod.load())["agent"]["agent_token"] == "geheim"
    s_mod.clear_token()
    assert s_mod.load()["agent_token"] == ""


def test_theme_validation(agent_settings_tmp):
    s_mod = agent_settings_tmp
    s_mod.init()
    s_mod.save({"theme": "radler"})
    assert s_mod.load()["theme"] == "radler"
    s_mod.save({"theme": "pink"})
    assert s_mod.load()["theme"] == "radler"


def test_upgrade_from_v14_database(agent_settings_tmp, tmp_path):
    """Eine agent.db von v1.4 behält manuelle Werte und bekommt die neuen Schlüssel."""
    s_mod = agent_settings_tmp
    conn = sqlite3.connect(tmp_path / "agent.db")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for k, v in {"device_name": "PC-Alt", "gateway": "10.9.9.9", "ping_count": 5,
                 "_user_modified_keys": ["device_name", "gateway"]}.items():
        conn.execute("INSERT INTO settings VALUES (?, ?)", (k, json.dumps(v)))
    conn.commit()
    conn.close()
    s_mod.init()
    s = s_mod.load()
    assert s["device_name"] == "PC-Alt" and s["gateway"] == "10.9.9.9"
    assert s["ping_count"] == s_mod.DEFAULTS["ping_count"]  # nicht manuell -> Empfehlung
    assert s["agent_token"] == "" and s["theme"] == "unifi"


def test_to_agent_cfg(agent_settings_tmp):
    s_mod = agent_settings_tmp
    s_mod.init()
    cfg = s_mod.to_agent_cfg({**s_mod.load(), "internet": "1.1.1.1, ,9.9.9.9", "server_url": "http://x/"})
    assert cfg["targets"]["internet"] == ["1.1.1.1", "9.9.9.9"]
    assert cfg["agent"]["server_url"] == "http://x"
    assert cfg["anomaly"]["traceroute_on_anomaly"] is True


# --------------------------------------------------------------------------- Zwischenspeicher

def test_outbox_flush_stops_on_error_and_keeps_paths(tmp_path):
    box = Outbox(tmp_path / "o.db", max_rows=3)
    for i in range(5):
        box.put({"n": i}, "/api/v2/traceroute" if i == 4 else "/api/report")
    assert box.count() == 3  # älteste fallen weg

    got = []

    def flaky(path, p):
        if p["n"] == 3:
            raise ConnectionError("weg")
        got.append((path, p["n"]))

    try:
        box.flush(flaky)
    except ConnectionError:
        pass
    assert got == [("/api/report", 2)] and box.count() == 2
    assert box.flush(lambda path, p: got.append((path, p["n"]))) == 2
    assert got[-1] == ("/api/v2/traceroute", 4) and box.count() == 0
    box.close()


def test_outbox_migrates_v14_file(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL)")
    conn.execute("INSERT INTO outbox (payload) VALUES (?)", (json.dumps({"ts": 1.0}),))
    conn.commit()
    conn.close()
    box = Outbox(tmp_path / "old.db")
    got = []
    assert box.flush(lambda path, p: got.append((path, p))) == 1
    assert got == [("/api/report", {"ts": 1.0})]
    box.close()


# --------------------------------------------------------------------------- Optik

def test_theme_matches_design_tokens():
    tokens = json.loads((ROOT / "server/static/design/tokens.json").read_text(encoding="utf-8"))
    assert theme.DEFAULT_THEME == tokens["default_theme"]
    for name, t in tokens["themes"].items():
        assert theme.THEMES[name]["colors"] == t["colors"], name
        assert theme.THEMES[name]["font_family"] == t["font_family"]
        assert theme.THEMES[name]["font_family_mono"] == t["font_family_mono"]
        assert theme.THEMES[name]["card_radius_px"] == t["card_radius_px"]
        assert theme.THEMES[name]["label"] == t["label"]
    assert theme.FONT_SIZES_PT == tokens["font_sizes_pt"]
    assert theme.SPACING_PX == tokens["spacing_px"]
    assert theme.BAR == tokens["bar"]


def test_theme_helpers():
    assert theme.tk_font_family("unifi") == "Segoe UI"
    assert theme.tk_font_family("radler") == "Martian Mono"
    assert theme.colors("gibtsnicht") == theme.colors("unifi")
    assert theme.mix("#ffffff", "#000000", 0.5) == "#808080"


# --------------------------------------------------------------------------- Anzeige

def _status(**kw):
    base = {"running": True, "server": "ok", "server_url": "http://srv", "token_set": False,
            "outbox": 0, "measurements": [], "wlan": None, "connection_type": "WLAN"}
    base.update(kw)
    return base


def test_chip_states():
    assert status_view.chip({"running": False}) == ("Gestoppt", "muted")
    assert status_view.chip(_status(server="offline"))[1] == "error"
    assert status_view.chip(_status(server="auth"))[0] == "Token abgelehnt"
    assert status_view.chip(_status(measurements=[{"level": "ok"}]))[1] == "ok"
    assert status_view.chip(_status(measurements=[{"level": "ok"}, {"level": "warning"}]))[1] == "warning"
    assert status_view.chip(_status(measurements=[{"level": "critical"}]))[1] == "error"


def test_wlan_view_variants():
    w = {"ssid": "Heimnetz", "wlan_signal_percent": 35, "rssi_dbm": -82, "rssi_estimated": True,
         "band": "2.4", "wlan_channel": 6, "tx_rate_mbps": 72.2, "rx_rate_mbps": 72.2, "bssid": "aa:bb"}
    v = status_view.wlan_view(_status(wlan=w))
    assert v["title"] == "WLAN Heimnetz" and v["bar"] == 35 and v["level"] == "error"
    rows = dict((k, val) for k, val, _ in v["rows"])
    assert rows["Signal"] == "35 % · ≈ -82 dBm"
    assert rows["Band"] == "2,4 GHz · Kanal 6"
    assert rows["Rate"] == "72 Mbit/s"
    assert status_view.wlan_view(_status(wlan=None, connection_type="LAN"))["title"] == "Kabel (LAN)"
    blocked = status_view.wlan_view(_status(wlan=None, wlan_problem="location_permission"))
    assert blocked["level"] == "warning" and "Ortung" in blocked["rows"][0][1]


def test_target_rows_and_activity():
    rows = status_view.target_rows(_status(measurements=[
        {"label": "Gateway", "ip": "192.168.1.1", "avg_latency_ms": 2.25, "jitter_ms": 0.5,
         "loss_percent": 0.0, "level": "ok"},
        {"label": "Internet-1", "ip": "1.1.1.1", "avg_latency_ms": None, "jitter_ms": None,
         "loss_percent": 100.0, "level": "critical"}]))
    assert rows[0]["latency"] == "2,2 ms" or rows[0]["latency"] == "2,3 ms"
    assert rows[1]["latency"] == "–" and rows[1]["level"] == "error" and rows[1]["loss"] == "100,0 %"
    act = status_view.activity_lines(_status(
        last_traceroute={"ts": 1.0, "target": "1.1.1.1", "trigger": "command", "summary": "2 Hops",
                         "ok": True, "sent": False},
        last_command={"id": 3, "kind": "measure_now", "ts": 1.0}, commands_total=4), now=61.0)
    texts = {k: v for k, v, _ in act}
    assert texts["Letzte Traceroute"] == "1.1.1.1: 2 Hops (Auftrag, vor 1 min), zwischengespeichert"
    assert texts["Letzter Auftrag"] == "#3 Sofort messen (vor 1 min)"
    assert texts["Aufträge gesamt"] == "4"


def test_server_lines_and_ago():
    rows = status_view.server_lines(_status(server="offline", server_since=100.0, outbox=12), now=160.0)
    assert rows[0] == ("Status", "nicht erreichbar (vor 1 min)", "error")
    assert ("Zwischenspeicher", "12 Meldung(en)", "warning") in rows
    assert status_view.ago(None) == "–"
    assert status_view.ago(0.0 + 1, now=3 * 3600 + 1) == "vor 3 h 0 min"
