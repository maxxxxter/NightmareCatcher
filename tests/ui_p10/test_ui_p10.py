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
