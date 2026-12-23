"""Rauchtest für das Agent-Fenster: baut es in allen drei Themes auf, spielt
Statusbilder ein und öffnet die Einstellungen. Läuft nur mit tkinter und
Bildschirm (unter Linux z. B. mit xvfb-run), sonst übersprungen."""
import os
import sys
import time

import pytest

tk = pytest.importorskip("tkinter")

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("kein Bildschirm (DISPLAY) - Fenster-Test übersprungen", allow_module_level=True)

STATUS = {
    "running": True, "device_name": "PC-Test", "floor": "EG", "server_url": "http://srv", "token_set": True,
    "server": "ok", "server_since": 1.0, "last_report_ts": time.time() - 4, "last_cycle_ts": time.time() - 4, "outbox": 3,
    "connection_type": "WLAN",
    "wlan": {"ssid": "Heimnetz", "bssid": "aa:bb:cc:dd:ee:01", "wlan_signal_percent": 55, "rssi_dbm": -72,
             "rssi_estimated": False, "wlan_channel": 36, "band": "5", "tx_rate_mbps": 433.3,
             "rx_rate_mbps": 390.0},
    "wlan_problem": None,
    "measurements": [
        {"label": "Gateway", "ip": "192.168.1.1", "loss_percent": 0.0, "avg_latency_ms": 2.1, "jitter_ms": 0.4, "level": "ok"},
        {"label": "Internet-1", "ip": "1.1.1.1", "loss_percent": 12.5, "avg_latency_ms": 31.0, "jitter_ms": 14.0, "level": "critical"},
    ],
    "events_last_cycle": 1, "traces_running": 1,
    "last_traceroute": {"ts": 1.0, "target": "1.1.1.1", "trigger": "anomaly", "hops": 7,
                        "summary": "7 Hops, Ziel erreicht", "ok": True, "sent": True, "id": 4},
    "last_command": {"id": 12, "kind": "traceroute", "ts": 1.0, "trigger": "mark"}, "commands_total": 2,
}


@pytest.mark.parametrize("theme_name", ["unifi", "hell", "radler"])
def test_window_builds_and_renders(agent_settings_tmp, monkeypatch, theme_name):
    import agent_gui
    agent_settings_tmp.init()
    agent_settings_tmp.save({"theme": theme_name})
    monkeypatch.setattr(agent_gui.AgentGUI, "_setup_tray", lambda self: None)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"Tk nicht startbar: {e}")
    try:
        gui = agent_gui.AgentGUI(root)
        assert gui.p.name == theme_name
        gui.status_queue.put(dict(STATUS))
        gui.log_queue.put("Testzeile")
        gui._drain_queues()
        root.update()
        assert gui.chip.cget("text") == "Störung"
        assert gui.conn_title.cget("text") == "WLAN Heimnetz"
        assert gui.start_btn.cget("text") == "Agent stoppen"
        gui.status_queue.put({**STATUS, "wlan": None, "wlan_problem": "location_permission"})
        gui._drain_queues()
        root.update()
        assert gui.conn_title.cget("text") == "WLAN-Werte gesperrt"
        dlg = agent_gui.SettingsDialog(root, gui.p, on_saved=lambda: None)
        root.update()
        dlg.vars["floor"].set("1.OG")
        dlg._save()
        assert agent_settings_tmp.load()["floor"] == "1.OG"
        if os.environ.get("NC_GUI_SHOT"):
            root.update()
            os.system(f"import -window root {os.environ['NC_GUI_SHOT']}-{theme_name}.png")
    finally:
        root.destroy()
