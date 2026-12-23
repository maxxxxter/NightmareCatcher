"""Paket p10-d1: Dispatcher-Funde (Zurückhalten, Stufe, Baseline, Mail-Cooldown) und MQTT-Stufe."""
import time

import pytest


def test_mqtt_state_uses_real_incident_level(notify_db):
    from nc.db import repo_incidents
    from nc.notify import mqtt
    from nc.settings import store
    s = store.get_all(mask_secrets=False)
    inc = repo_incidents.open_incident("Switch EG weg", "device_offline", 0.9, {"level": "critical"})
    assert mqtt.build_state(s)["status"] == "critical"
    repo_incidents.update(inc, confidence=0.5)          # "Möglicherweise" -> wie Übersicht nur warning
    assert mqtt.build_state(s)["status"] == "warning"
