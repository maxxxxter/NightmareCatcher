"""Korrekturen aus dem Oberflächen-Review (P10-D3): reine Logik unter Node."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node nicht installiert")
def test_ui_fixes_node():
    r = subprocess.run([NODE, "--test", str(Path(__file__).with_name("ui_fixes.test.mjs"))],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_settings_demo_fixture_matches_schema_without_secrets():
    """Demo-Modus der Einstellungen: Fixture vorhanden, passt zum Schema, keine Geheimnisse."""
    import json

    from nc.settings import schema
    fix = json.loads((ROOT / "server" / "static" / "dev" / "fixtures" / "settings.json").read_text(encoding="utf-8"))
    for key in ("/api/v2/admin/status", "/api/v2/admin/settings/schema", "/api/v2/admin/settings"):
        assert key in fix, key
    values = fix["/api/v2/admin/settings"]
    # Teilmenge genügt (neue Schlüssel zeigt die Demo mit Standardwert); veraltete Schlüssel nicht.
    assert set(values) <= set(schema.DEFAULTS), "Fixture settings.json neu erzeugen (Schema geändert)"
    for s in fix["/api/v2/admin/settings/schema"]["settings"]:
        if s.get("secret"):
            assert values.get(s["key"]) in (True, False, None), f"Geheimnis im Klartext: {s['key']}"
    for key in schema.SECRET_KEYS:
        assert values.get(key) in (True, False, None), f"Geheimnis im Klartext: {key}"
    assert "/api/v2/admin/settings/export" not in fix
