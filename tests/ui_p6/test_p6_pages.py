"""Prüfungen für P6 (Übersicht + Störungen): Beispieldaten gegen den API-Vertrag,
Seitenvertrag, Sicherheit, Logik (Node) und ein Rauchtest im Browser (Node + Playwright)."""
import json
import re
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from nc.api import models

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "server" / "static"
PAGES = STATIC / "js" / "pages"
P6_FILES = sorted(list((PAGES / "overview").glob("*")) + list((PAGES / "incidents").glob("*")))
FIX = STATIC / "dev" / "fixtures"
NODE = shutil.which("node")


def _fixture(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def test_overview_fixtures_match_contract():
    f = _fixture("overview")
    models.OverviewOut.model_validate(f["/api/v2/overview"])
    lan = models.LanThroughputOut.model_validate(f["/api/v2/lan/throughput"])
    assert any(i.utilization_pct is None for i in lan.items), "Fall ohne Link-Geschwindigkeit fehlt"
    for e in f["/api/v2/events"]:
        models.EventWithRelatedOut.model_validate(e)
    models.HealthSummaryOut.model_validate(f["/api/health-summary"])


def test_incident_fixtures_match_contract():
    f = _fixture("incidents")
    lst = models.IncidentListOut.model_validate(f["/api/v2/incidents"])
    for inc in lst.items:
        detail = models.IncidentDetailOut.model_validate(f[f"/api/v2/incidents/{inc.id}"])
        assert detail.id == inc.id
    for e in f["/api/v2/events"]:
        models.EventWithRelatedOut.model_validate(e)


def test_pages_export_contract_and_no_placeholder():
    for page in ("overview", "incidents"):
        src = (PAGES / page / "index.js").read_text(encoding="utf-8")
        assert "export default" in src and "mount(" in src and "update(" in src and "unmount(" in src
        assert "placeholderPage" not in src
        assert f"fixtures: '{page}'" in src


def test_no_html_injection_and_only_tokens():
    for f in P6_FILES:
        text = f.read_text(encoding="utf-8")
        if f.suffix == ".js":
            assert not re.search(r"\.(innerHTML|outerHTML)\s*\+?=|insertAdjacentHTML", text), f.name
            assert "setInterval(" not in text, f"{f.name}: Seiten pollen nicht selbst"
        if f.suffix == ".css":
            body = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body), f"{f.name}: feste Farbe statt Token"
            for sel in re.findall(r"^\s*([.#][^{]+)\{", body, flags=re.M):
                for part in sel.split(","):
                    cls = part.strip().split()[0]
                    assert cls.startswith((".pg-overview", ".pg-incidents", ".pg-p6-")), f"{f.name}: {cls}"


@pytest.mark.skipif(NODE is None, reason="node nicht installiert")
def test_logic_node():
    r = subprocess.run([NODE, "--test", str(Path(__file__).with_name("logic.test.mjs"))], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


SMOKE = r"""
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const out = {};
  for (const [name, path, sel] of JSON.parse(process.argv[2])) {
    const p = await b.newPage();
    const errs = [];
    p.on('pageerror', e => errs.push(e.message));
    await p.goto(process.argv[3] + path);
    try { await p.waitForSelector(sel, { timeout: 8000 }); out[name] = { ok: true, errs }; }
    catch (e) { out[name] = { ok: false, errs: [...errs, e.message] }; }
    out[name].text = (await p.textContent('#page')) || '';
    await p.close();
  }
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(2); });
"""


def _has_playwright():
    if NODE is None:
        return False
    return subprocess.run([NODE, "-e", "require('playwright')"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _has_playwright(), reason="Node-Playwright nicht verfügbar")
def test_browser_smoke_demo(tmp_path):
    handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "server"))
    handler.log_message = lambda *a, **k: None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}/static/index.html?demo=1"
        jobs = [
            ["overview", "#/overview", ".pg-overview-gauge"],
            ["incidents", "#/incidents", ".table tbody tr.is-clickable"],
            ["detail", "#/incidents/31", ".pg-incidents-tl__item"],
        ]
        script = tmp_path / "smoke.js"
        script.write_text(SMOKE, encoding="utf-8")
        r = subprocess.run([NODE, str(script), json.dumps(jobs), base], capture_output=True, text=True, timeout=90,
                           cwd=tmp_path)
        assert r.returncode == 0, r.stderr
        res = json.loads(r.stdout.strip().splitlines()[-1])
        for name, v in res.items():
            assert v["ok"] and not v["errs"], (name, v["errs"])
        assert "Wahrscheinlich: AP 1.OG" in res["overview"]["text"]
        assert "Interner Verkehr" in res["overview"]["text"]
        assert "WLAN 1.OG ausgelastet" in res["incidents"]["text"]
        assert "Traceroute Notebook-Marc" in res["detail"]["text"]
    finally:
        srv.shutdown()
