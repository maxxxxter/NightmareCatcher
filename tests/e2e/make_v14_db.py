"""Erzeugt eine echte v1.4-Datenbank mit dem Code von v1.4 (v1.4.0, Commit c6131b2).

Ablauf: v1.4-Stand per ``git archive`` in einen Temp-Ordner holen, den alten Server
(``server/main.py`` über uvicorn) mit leerer DB starten, gegen den simulierten
UniFi-Controller abfragen lassen, über die alte API Einstellungen (inkl. UniFi-Zugang,
Mail, Geräte-Wächter), Admin-Passwort und Etagen-Zuordnung setzen, Agent-Reports
(auch rückdatiert, für Verlauf und Heatmap) und einen Marker schicken, dann den Server
beenden und mit dem alten ``db.py`` noch Speedtest-Altdaten eintragen.

    python tests/e2e/make_v14_db.py /tmp/v14.db

Gibt die erwarteten Werte als JSON aus (die Migrationsprobe vergleicht damit).
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

try:
    from .conftest import Proc, free_port, git_archive_v14, safe_env, wait_for_http, wait_until, write_ping_file
    from .fakes import unifi_controller as uc
except ImportError:  # als Skript
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tests.e2e.conftest import (  # type: ignore[no-redef]
        Proc, free_port, git_archive_v14, safe_env, wait_for_http, wait_until, write_ping_file,
    )
    from tests.e2e.fakes import unifi_controller as uc  # type: ignore[no-redef]

ADMIN_PASSWORD = "Alt-Admin-14!"

V14_SETTINGS = {
    "unifi_enabled": True, "unifi_username": uc.USERNAME, "unifi_password": uc.PASSWORD,
    "unifi_site": "default", "unifi_poll_interval_seconds": 30,
    "loss_percent_warn": 2.5, "jitter_ms_warn": 12.0,            # eigene Schwellwerte
    "event_cooldown_seconds": 240,
    "mail_enabled": True, "mail_smtp_host": "smtp.example.org", "mail_smtp_port": 587,
    "mail_use_tls": True, "mail_username": "nc@example.org", "mail_password": "Mail-Geheim-14",
    "mail_from": "nc@example.org", "mail_to": "admin@example.org", "mail_report_interval_hours": 12,
    "mail_instant_alerts": True,
    "watch_targets": [{"name": "IPTV-Box", "host": "192.168.1.60", "port": None},
                      {"name": "NAS-Web", "host": "192.168.1.5", "port": 5000}],
    "ping_target_local": "192.168.1.1", "ping_target_internet": "1.1.1.1",
    "wan_max_mbps": 1000, "speedtest_interval_hours": 6,      # in 2.0 entfernt
    "monitor_wifi": False,                                      # bewusst abgeschaltet
}


def build_v14_db(db_path: Path, work: Path) -> dict:
    """Erzeugt db_path mit dem v1.4-Server. work: Arbeitsordner (Code, Logs)."""
    work.mkdir(parents=True, exist_ok=True)
    old = git_archive_v14(work / "v14")
    logs = work / "logs"
    logs.mkdir(exist_ok=True)
    write_ping_file(work, {"192.168.1.1": {"rtt": 0.7}, "1.1.1.1": {"rtt": 11.0}, "192.168.1.60": {"rtt": 2.0}})

    ctrl, ctrl_srv = uc.start()
    port = free_port()
    cfg = work / "v14-config.yaml"
    cfg.write_text(f"server:\n  host: 127.0.0.1\n  port: {port}\ndatabase:\n  path: {db_path}\n"
                   f"unifi:\n  controller_url: {ctrl_srv.url}\n", encoding="utf-8")
    env = safe_env(work, {"NETDIAG_CONFIG": str(cfg)})
    proc = Proc("v14-server", [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
                               "--port", str(port)], cwd=old / "server", env=env, log_dir=logs)
    base = f"http://127.0.0.1:{port}"
    expected: dict = {}
    try:
        wait_for_http(f"{base}/api/ping", proc)
        c = httpx.Client(base_url=base, timeout=15, trust_env=False)
        r = c.put("/api/settings", json=V14_SETTINGS)
        assert r.status_code == 200, r.text
        r = c.put("/api/admin/password", json={"password": ADMIN_PASSWORD})
        assert r.status_code == 200 and r.json().get("success", True), r.text
        # UniFi-Abruf des alten Servers abwarten (Geräte + automatische Etagen)
        wait_until(lambda: len(c.get("/api/unifi/devices").json()) == 5, 40, what="v1.4-UniFi-Abruf")
        # manuelle Etage übersteuert die Automatik
        r = c.put("/api/unifi/floor-map", json={uc.GW: "Keller"},
                  headers={"X-Admin-Password": ADMIN_PASSWORD})
        assert r.status_code == 200, r.text

        now = time.time()
        n_meas = 0
        for i, age_h in enumerate([47, 30, 26, 5, 1, 0.1]):
            ts = now - age_h * 3600
            loss_recv = 6 if i == 2 else 8
            body = {"device_name": "PC-Alt", "floor": "2.OG", "ts": ts, "connection_type": "WLAN",
                    "wlan_signal_percent": 71, "wlan_channel": 36,
                    "measurements": [
                        {"target_label": "Gateway", "target_ip": "192.168.1.1", "sent": 8, "received": 8,
                         "avg_latency_ms": 2.1 + i, "jitter_ms": 0.4},
                        {"target_label": "Internet-1", "target_ip": "1.1.1.1", "sent": 8, "received": loss_recv,
                         "avg_latency_ms": 14.0 + i, "jitter_ms": 1.5}],
                    "events": ([{"severity": "critical", "category": "packet_loss",
                                 "message": "Auffällig zu Internet-1 (1.1.1.1): 25.0% Verlust",
                                 "detail": {"target_label": "Internet-1", "loss_percent": 25.0}}]
                               if i == 2 else [])}
            r = c.post("/api/report", json=body)
            assert r.status_code == 200, r.text
            n_meas += 2
        r = c.post("/api/mark", json={"note": "Alter Marker aus v1.4"})
        assert r.status_code == 200, r.text
        time.sleep(1)
        expected["events"] = c.get("/api/events?limit=1000").json()
        expected["status"] = c.get("/api/status").json()
        expected["devices"] = c.get("/api/unifi/devices").json()
        expected["settings"] = c.get("/api/settings").json()
        expected["measurements_posted"] = n_meas
        c.close()
    finally:
        proc.stop()
        ctrl_srv.stop()
    # Speedtest-Altdaten mit dem alten db.py (in 2.0 nur noch lesbar)
    code = ("import sys, time, db; db.init(sys.argv[1]); t=time.time();"
            "db.insert_speedtest(t-7200, 912.4, 47.9, 9.0); db.insert_speedtest(t-3600, 455.0, 40.1, 18.0)")
    subprocess.run([sys.executable, "-c", code, str(db_path)], cwd=old / "server", check=True,
                   env=safe_env(work), timeout=60)
    expected["speedtests"] = 2
    expected["admin_password"] = ADMIN_PASSWORD
    expected["v14_log"] = proc.log()[-3000:]
    return expected


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "v14-beispiel.db").resolve()
    if out.exists():
        sys.exit(f"{out} existiert schon")
    with tempfile.TemporaryDirectory() as d:
        exp = build_v14_db(out, Path(d))
    exp.pop("v14_log", None)
    print(json.dumps({"db": str(out), "events": len(exp["events"]), "devices": len(exp["devices"]),
                      "measurements": exp["measurements_posted"], "speedtests": exp["speedtests"]}, indent=2))
