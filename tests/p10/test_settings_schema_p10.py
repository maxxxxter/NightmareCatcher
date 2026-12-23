"""P10-A2: neue Einstellungen erscheinen im Schema (und damit automatisch auf der Einstellungen-Seite)."""


def test_new_keys_in_schema(clients):
    remote, _ = clients
    specs = {s["key"]: s for s in remote.get("/api/v2/admin/settings/schema").json()["settings"]}
    expected = {
        "notify_quiet_critical": ("bool", True, "notify"),
        "notify_dashboard_url": ("str", "", "notify"),
        "mqtt_interval_seconds": ("int", 60, "mqtt"),
        "diagnosis_min_confidence": ("float", 0.4, "diagnosis"),
        "incident_close_after_seconds": ("int", 600, "diagnosis"),
    }
    for key, (typ, default, group) in expected.items():
        s = specs[key]
        assert (s["type"], s["default"], s["group"]) == (typ, default, group), key
        assert s["label"] and (s["help"] or s["unit"]), key


def test_new_keys_validated(clients):
    _, local = clients
    r = local.put("/api/v2/admin/settings", json={"mqtt_interval_seconds": 2, "diagnosis_min_confidence": 1.5})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"mqtt_interval_seconds", "diagnosis_min_confidence"}
    r = local.put("/api/v2/admin/settings", json={"notify_quiet_critical": False, "mqtt_interval_seconds": 120})
    assert r.status_code == 200 and r.json()["notify_quiet_critical"] is False
