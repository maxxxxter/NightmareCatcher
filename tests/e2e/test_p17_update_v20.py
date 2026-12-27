"""P17: Update 2.0 → 2.1 mit echtem 2.0-Code und einem 2.0-Agenten.

1. 2.0 (Stand von claude/nc2-integration, per ``git archive``) startet auf einer neuen
   Datenbank; Einstellungen kommen über die 2.0-API (gemeinsames Agent-Token,
   Gerätenamen), ein 2.0-Agent meldet mit diesem Token.
2. 2.1 startet auf genau dieser Datei: Sicherung ``.v2-backup``, Schema 3, Stufe 2
   (Server-Modul an), kein Assistent, Messwerte und Einstellungen übernommen.
3. Derselbe 2.0-Agent meldet weiter an 2.1 (gemeinsames Token), ein Agent mit falschem
   Token wird abgelehnt; danach kann 2.1 zusätzlich per Code koppeln, und der alte
   Agent meldet trotzdem weiter.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys

import httpx
import pytest
import yaml

from .conftest import (ROOT, Api, Proc, agent_config, free_port, safe_env, start_agent, start_new_server,
                       wait_for_http, wait_until, write_ping_file)

pytestmark = pytest.mark.e2e

V20_REF = os.environ.get("NC_E2E_V20_REF", "origin/claude/nc2-integration")
TOKEN = "gemeinsames-token-aus-2.0"


def _archive_v20(dest):
    ok = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{V20_REF}^{{commit}}"], cwd=ROOT,
                        capture_output=True).returncode == 0
    if not ok:
        subprocess.run(["git", "fetch", "-q", "origin", "claude/nc2-integration:refs/remotes/origin/claude/nc2-integration"],
                       cwd=ROOT, capture_output=True, timeout=60)
    arch = subprocess.run(["git", "archive", V20_REF, "server", "agent", "common"], cwd=ROOT, capture_output=True,
                          timeout=60)
    if arch.returncode != 0:
        pytest.skip(f"2.0-Stand ({V20_REF}) nicht verfügbar: {arch.stderr.decode()[:200]}")
    dest.mkdir(parents=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=arch.stdout, check=True)
    version = (dest / "common" / "ncommon" / "version.py").read_text(encoding="utf-8")
    assert 'APP_VERSION = "v2.0.0"' in version, "Archiv ist nicht 2.0"
    return dest


def _count(db, sql, *args):
    con = sqlite3.connect(str(db), timeout=10)
    try:
        return con.execute(sql, args).fetchone()[0]
    finally:
        con.close()


def test_update_20_auf_21(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    write_ping_file(tmp_path, {"192.168.1.1": {"rtt": 0.7}, "1.1.1.1": {"rtt": 10.0}})
    v20 = _archive_v20(tmp_path / "v20")
    db = tmp_path / "netdiag.db"
    port = free_port()
    url = f"http://127.0.0.1:{port}"

    # 1. 2.0 erzeugt die Datenbank ------------------------------------------------
    cfg = tmp_path / "v20-config.yaml"
    cfg.write_text(yaml.safe_dump({"server": {"host": "127.0.0.1", "port": port}, "database": {"path": str(db)}}),
                   encoding="utf-8")
    old = Proc("server-2.0", [sys.executable, str(v20 / "server" / "run.py"), "--no-browser", "--no-tray"],
               cwd=tmp_path, env=safe_env(tmp_path, {"NETDIAG_CONFIG": str(cfg)}), log_dir=logs)
    agent_cfg = agent_config(tmp_path / "agent20.yaml", name="PC-Agent-20", floor="EG", server_url=url,
                             gateway="192.168.1.1", internet=["1.1.1.1"])
    agent_cfg.write_text(agent_cfg.read_text(encoding="utf-8").replace("agent_token: ''", f"agent_token: {TOKEN}"),
                         encoding="utf-8")
    agent = None
    try:
        wait_for_http(f"{url}/api/ping", old)
        with httpx.Client(base_url=url, timeout=10, trust_env=False) as c:   # 2.0: localhost darf ohne Passwort
            r = c.put("/api/v2/admin/settings", json={"agent_token": TOKEN, "ping_target_local": "192.168.1.1"})
            assert r.status_code == 200, r.text
        agent = start_agent(tmp_path, logs, agent_cfg, "agent-20", agent_dir=v20 / "agent")
        wait_until(lambda: _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'"),
                   40, what="2.0-Agent meldet an 2.0", show=lambda: agent.log()[-1500:])
    finally:
        old.stop()
    before = _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'")
    assert _count(db, "PRAGMA user_version") == 2

    # 2. 2.1 auf derselben Datei ---------------------------------------------------
    new = start_new_server(tmp_path, db, port, logs, name="server-2.1-auf-2.0-db")
    api = Api(url, db)
    try:
        assert (tmp_path / "netdiag.db.v2-backup").exists(), "Sicherung vor der Migration"
        assert _count(db, "PRAGMA user_version") == 3
        caps = api.json("/api/v2/meta/capabilities")
        assert caps["stage"] == "server", "bestehende Installation bleibt Heimnetz-Server"
        assert caps["setup"]["completed"] is True, "kein Assistent nach dem Update"
        assert _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'") >= before
        st = api.json("/api/v2/admin/pairing")
        assert st["shared_token_set"] is True and st["agents"] == []
        assert api.json("/api/version")["current"] == "v2.1.0"

        # 3. Der 2.0-Agent meldet weiter (läuft die ganze Zeit, puffert die Pause) -----
        n = _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'")
        wait_until(lambda: _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'") > n,
                   40, what="2.0-Agent meldet an 2.1", show=lambda: agent.log()[-1500:])
        bad = httpx.post(f"{url}/api/report", json={"device_name": "Fremd", "measurements": []},
                         headers={"X-Agent-Token": "falsch"}, timeout=10, trust_env=False)
        assert bad.status_code == 401

        # ... auch nachdem 2.1 zusätzlich einen Agenten per Code gekoppelt hat
        code = api.post("/api/v2/admin/pairing/code").json()["pairing"]["code"]
        claim = httpx.post(f"{url}/api/v2/pairing/claim", json={"code": code, "device_name": "Neu-21"},
                           timeout=10, trust_env=False)
        assert claim.status_code == 200, claim.text
        n = _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'")
        wait_until(lambda: _count(db, "SELECT COUNT(*) FROM measurements WHERE device_name = 'PC-Agent-20'") > n,
                   30, what="2.0-Agent meldet nach der ersten Kopplung weiter")
        assert agent.alive() and new.alive()
        assert "Traceback" not in new.log(), new.log()[-3000:]
    finally:
        api.close()
        if agent is not None:
            agent.stop()
        new.stop()
