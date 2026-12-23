"""Fixtures für die Agent-Tests (Paket P1).

agent/ wird in den Suchpfad gehängt; die Agent-Module importieren ncommon
über agent/_paths.py selbst.
"""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parents[2] / "agent"
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


@pytest.fixture()
def agent_settings_tmp(tmp_path, monkeypatch):
    import agent_settings
    monkeypatch.setattr(agent_settings, "BASE_DIR", tmp_path)
    monkeypatch.setattr(agent_settings, "DB_PATH", tmp_path / "agent.db")
    monkeypatch.setattr(agent_settings, "YAML_PATH", tmp_path / "config.yaml")
    agent_settings._reset_connection()
    yield agent_settings
    agent_settings._reset_connection()


def make_cfg(**agent_overrides) -> dict:
    agent = {"device_name": "PC-Test", "floor": "EG", "server_url": "http://srv",
             "report_interval_seconds": 10, "ping_count": 4, "agent_token": ""}
    agent.update(agent_overrides)
    return {
        "agent": agent,
        "targets": {"gateway": "192.168.1.1", "floor_switch": "", "internet": ["1.1.1.1", "8.8.8.8"]},
        "anomaly": {"loss_percent_trigger": 1.0, "jitter_ms_trigger": 10.0, "traceroute_on_anomaly": True},
    }


@pytest.fixture()
def cfg():
    return make_cfg()
