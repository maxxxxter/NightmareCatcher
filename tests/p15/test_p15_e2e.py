"""P15: Assistent, Hinweise und Einstellungen im echten Browser (braucht node + playwright)."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "settings"))
from test_settings_page import _free_port, _node_path  # noqa: E402


@pytest.mark.skipif(_node_path() is None, reason="node mit playwright nicht installiert")
def test_setup_wizard_in_browser(tmp_path):
    port = _free_port()
    env = dict(os.environ, NODE_PATH=_node_path() or "")
    here = Path(__file__).parent
    srv = subprocess.Popen([sys.executable, str(here / "_serve.py"), str(tmp_path / "e2e.db"), str(port), "--desktop"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        line = srv.stdout.readline().decode().strip()
        assert line.startswith("SESSION "), line
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run(["node", str(here / "e2e_setup.cjs"), f"http://127.0.0.1:{port}", line.split(" ", 1)[1], "-"],
                           env=env, capture_output=True, text=True, timeout=180, check=False)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        srv.terminate()
        srv.wait(timeout=10)
