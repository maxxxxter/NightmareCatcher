"""Tests für Paket P8 (Einstellungen-Seite): Aufbau, Schema-Abdeckung, benutzte Endpunkte, E2E im Browser."""
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "server" / "static"
PAGE = STATIC / "js" / "pages" / "settings"


def _read(name: str) -> str:
    return (PAGE / name).read_text(encoding="utf-8")


def test_page_files_exist():
    for f in ("index.js", "form.js", "fields.js", "layout.js", "cards.js", "admin-api.js", "settings.css"):
        assert (PAGE / f).is_file(), f
    src = _read("index.js")
    assert "export default" in src and "placeholderPage" not in src


def test_old_settings_page_replaced_by_redirect(clients):
    assert not (STATIC / "settings.html").exists()
    remote, _ = clients
    r = remote.get("/settings", follow_redirects=False)
    assert r.headers["location"] == "/#/settings"


def test_no_innerhtml_in_page():
    for f in PAGE.glob("*.js"):
        assert not re.search(r"\.(innerHTML|outerHTML)\s*\+?=|insertAdjacentHTML", f.read_text(encoding="utf-8")), f.name


def test_css_uses_prefix_and_tokens():
    css = _read("settings.css")
    selectors = re.findall(r"(?m)^\s*([.#][^{@]+)\{", css)
    for sel in selectors:
        for part in sel.split(","):
            assert part.strip().startswith(".pg-settings"), part
    # keine festen Farben, nur Tokens
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", css)
    assert not re.search(r"rgba?\(", css)


def test_every_schema_group_has_a_place():
    from nc.settings import schema
    layout = _read("layout.js")
    placed = set(re.findall(r"'([a-z_]+)'", re.search(r"SECTIONS = \[(.*?)\];", layout, re.DOTALL).group(1)))
    missing = set(schema.GROUPS) - placed
    assert not missing, f"Gruppen ohne Abschnitt (landen unter 'Weitere'): {missing}"


def test_lan_throughput_settings_present():
    from nc.settings import schema
    for key in ("lan_util_warn_pct", "lan_util_crit_pct", "monitor_lan_throughput"):
        assert key in schema.BY_KEY
    assert "monitor_lan_throughput: 'lan'" in _read("layout.js")


def test_threshold_pairs_complete():
    """Die Seite paart …_warn/…_crit. Jede Warnschwelle braucht ihr Gegenstück in derselben Gruppe."""
    from nc.settings import schema
    for s in schema.SETTINGS:
        if re.search(r"(^|_)warn(_|$)", s.key) and s.threshold:
            crit = re.sub(r"(^|_)warn(_|$)", r"\1crit\2", s.key, count=1)
            if crit in schema.BY_KEY:
                assert schema.BY_KEY[crit].group == s.group, s.key


def test_used_endpoints_exist(clients):
    """Alle Admin-Endpunkte, die die Seite aufruft, antworten lokal."""
    _remote, local = clients
    src = "".join(_read(f) for f in ("index.js", "cards.js"))
    for url in ("/api/v2/admin/status", "/api/v2/admin/settings/schema", "/api/v2/admin/settings",
                "/api/v2/admin/settings/export", "/api/v2/admin/autostart", "/api/v2/admin/loops",
                "/api/v2/unifi/devices", "/api/v2/meta/floors"):
        assert url in src, url
        assert local.get(url).status_code == 200, url


def test_partial_put_and_errors(clients):
    _remote, local = clients
    r = local.put("/api/v2/admin/settings", json={"lan_util_warn_pct": 65, "monitor_lan_throughput": False})
    assert r.status_code == 200
    assert r.json()["lan_util_warn_pct"] == 65 and r.json()["monitor_lan_throughput"] is False
    r = local.put("/api/v2/admin/settings", json={"lan_util_crit_pct": 150})
    assert r.status_code == 422 and "lan_util_crit_pct" in r.json()["errors"]


def test_remote_needs_password(clients):
    remote, _local = clients
    assert remote.get("/api/v2/admin/settings").status_code in (401, 403)
    assert remote.get("/api/v2/admin/settings/schema").status_code == 200


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _node_path() -> str | None:
    if shutil.which("node") is None:
        return None
    env = dict(os.environ)
    if shutil.which("npm"):
        root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=False).stdout.strip()
        env["NODE_PATH"] = os.pathsep.join(p for p in (env.get("NODE_PATH"), root) if p)
    ok = subprocess.run(["node", "-e", "require('playwright')"], env=env, capture_output=True, check=False).returncode == 0
    return env.get("NODE_PATH", "") if ok else None


@pytest.mark.skipif(_node_path() is None, reason="node mit playwright nicht installiert")
def test_e2e_in_browser(tmp_path):
    port = _free_port()
    env = dict(os.environ, NODE_PATH=_node_path() or "")
    srv = subprocess.Popen([sys.executable, str(Path(__file__).with_name("_serve.py")), str(tmp_path / "e2e.db"), str(port)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        base = f"http://127.0.0.1:{port}"
        line = srv.stdout.readline().decode().strip()
        assert line.startswith("SESSION "), line
        secret = line.split(" ", 1)[1]
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run(["node", str(Path(__file__).with_name("e2e_settings.cjs")), base, secret],
                           env=env, capture_output=True, text=True, timeout=180, check=False)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        srv.terminate()
        srv.wait(timeout=10)
