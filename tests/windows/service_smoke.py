"""Windows-CI (P16): Server-EXE als echten Dienst einrichten, prüfen und wieder entfernen.

Läuft nur auf Windows mit Administratorrechten (GitHub-Runner) und nicht unter pytest:

    python tests/windows/service_smoke.py <Pfad zur EXE> <alter Desktop-Ordner>

Der alte Desktop-Ordner enthält config.yaml (Port) und netdiag.db aus dem Desktop-
Rauchtest davor. Geprüft wird:
 1. Einrichten mit Umzug der Daten (Markierung in der alten DB kommt im Dienst an)
 2. Dienst-Konfiguration: Autostart, virtuelles Dienstkonto, Wiederanlauf, Rechte
 3. Tray/Fenster-Weg: ui-key -> /session/launch -> Sitzung -> Admin-API (Startart service)
 4. Messung und Loops laufen im Dienst (lokale Messung, Benachrichtigungs-Loop)
 5. Absturz (Prozess hart beendet) -> SCM startet neu, API antwortet wieder
 6. Desktop-Start bei eingerichtetem Dienst wird Tray-Client (kein zweiter Kern)
 7. stop/start über die EXE
 8. Entfernen: Dienst weg, Daten zurück im alten Ordner
Nicht prüfbar in der CI: echter Windows-Neustart ohne Anmeldung (siehe docs/dienst.md).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml

sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # CI-Konsole ist sonst cp1252
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
EXE = Path(sys.argv[1]).resolve()
SRC = Path(sys.argv[2]).resolve()
DATA = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NightmareCatcher"
PORT = (yaml.safe_load((SRC / "config.yaml").read_text(encoding="utf-8")) or {}).get("server", {}).get("port", 8000)
BASE = f"http://127.0.0.1:{PORT}"
MARKER = "p16-ci-marker"


def step(msg):
    print(f"\n=== {msg}", flush=True)


def fail(msg):
    log = DATA / "nightmarecatcher-server.log"
    for f in (DATA / "service-admin.log", log):
        if f.exists():
            print(f"--- {f} ---")
            print(f.read_text(encoding="utf-8", errors="replace")[-6000:])
    raise SystemExit(f"FEHLER: {msg}")


def sh(*cmd, check=True, timeout=300):
    """Befehl mit Ausgabe in eine Datei statt einer Pipe: Eine Onefile-EXE hat einen
    Kindprozess, der eine geerbte Pipe offen hält; bei Zeitüberschreitung hinge das
    Auslesen sonst ewig. Bei Zeitüberschreitung wird der ganze Prozessbaum beendet."""
    import tempfile
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    with tempfile.TemporaryFile() as out_f:
        p = subprocess.Popen(list(cmd), stdout=out_f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            code = None
        out_f.seek(0)
        raw = out_f.read()
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.decode("cp1252", errors="replace")
    print(f"$ {' '.join(map(str, cmd))} -> {code}\n{out.strip()}", flush=True)
    if code is None:
        fail(f"{cmd} hängt (über {timeout} s)")
    if check and code != 0:
        fail(f"{cmd} ergab {code}")
    return code, out


def wait(fn, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    fail(f"Zeitüberschreitung: {what}")


def api_up():
    try:
        with httpx.Client(trust_env=False, timeout=3) as c:
            return c.get(f"{BASE}/api/version").status_code == 200
    except httpx.HTTPError:
        return False


def service_pid():
    _, out = sh("sc", "queryex", "NightmareCatcher", check=False)
    m = re.search(r"PID\s*:\s*(\d+)", out)
    return int(m.group(1)) if m and int(m.group(1)) else None


def session_client():
    key = (DATA / "ui-key").read_text(encoding="ascii").strip()
    c = httpx.Client(trust_env=False, timeout=10, base_url=BASE)
    r = c.post("/session/launch", headers={"X-NC-UI-Key": key})
    if r.status_code != 200:
        fail(f"/session/launch: {r.status_code} {r.text}")
    r = c.get(r.json()["launch_url"].replace(BASE, ""), follow_redirects=False)
    if r.status_code != 303 or "nc_session=" not in r.headers.get("set-cookie", ""):
        fail(f"/session/start ohne Sitzung: {r.status_code} {r.headers}")
    c.headers["Cookie"] = r.headers["set-cookie"].split(";")[0]
    return c


def port_free():
    import socket
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return False
    except OSError:
        return True


def main():
    step("Reste des Desktop-Rauchtests beenden")
    # Die Onefile-EXE besteht aus Bootloader + Python-Kindprozess; Stop-Process auf die
    # Bootloader-PID lässt das Kind (mit dem Port) weiterlaufen.
    sh("taskkill", "/F", "/T", "/IM", EXE.name, check=False)
    sh("tasklist", "/FI", f"IMAGENAME eq {EXE.name}", check=False)
    wait(port_free, 30, f"Port {PORT} frei")
    print("Dateien im alten Ordner:", sorted(p.name for p in SRC.iterdir()), flush=True)

    step("Markierung in die alte Desktop-DB schreiben")
    con = sqlite3.connect(str(SRC / "netdiag.db"))
    con.execute("INSERT INTO settings (key, value) VALUES ('p16_marker', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(MARKER),))
    con.commit()
    con.close()

    step("1. Dienst einrichten (mit Umzug)")
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ['USERNAME']}".lstrip("\\")
    code, _ = sh(str(EXE), "service", "install", "--from-dir", str(SRC), "--ui-user", user, check=False,
                 timeout=400)
    if code != 0:
        fail(f"service install ergab {code}")
    if not (SRC / "netdiag.db.im-dienst").exists() or (SRC / "netdiag.db").exists():
        fail("alte DB wurde nicht stillgelegt")
    if not (DATA / "netdiag.db").exists():
        fail("DB nicht im Dienst-Datenordner")
    installed = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NightmareCatcher" / EXE.name
    if not installed.exists():
        fail(f"EXE nicht nach {installed} kopiert")

    step("2. Dienst-Konfiguration")
    _, qc = sh("sc", "qc", "NightmareCatcher")
    for needle in ("AUTO_START", r"NT SERVICE\NightmareCatcher", "--service", str(installed)):
        if needle.lower() not in qc.lower():
            fail(f"sc qc ohne {needle!r}")
    _, qf = sh("sc", "qfailure", "NightmareCatcher")
    if qf.upper().count("RESTART") < 3:
        fail("Wiederanlauf nicht dreifach eingestellt")
    _, acl = sh("icacls", str(DATA))
    if "BUILTIN\\Users" in acl or "VORDEFINIERT\\Benutzer" in acl:
        fail("Datenordner für alle Nutzer lesbar")
    if "NT SERVICE\\NightmareCatcher" not in acl:
        fail("Dienstkonto fehlt in den Rechten")
    sh("netsh", "advfirewall", "firewall", "show", "rule", "name=NightmareCatcher Server")

    step("3. Start-Adresse wie Tray/Fenster, Admin-API")
    wait(api_up, 60, "API des Dienstes")
    c = session_client()
    svc = c.get("/api/v2/admin/service").json()
    print(svc)
    if svc["mode"] != "service" or svc["service"]["state"] != "running":
        fail(f"falscher Dienst-Status: {svc}")
    auto = c.get("/api/v2/admin/autostart").json()
    if not auto.get("service"):
        fail(f"Autostart im Dienst: {auto}")
    ro = sqlite3.connect(f"file:{DATA / 'netdiag.db'}?mode=ro", uri=True)
    try:
        row = ro.execute("SELECT value FROM settings WHERE key='p16_marker'").fetchone()
    finally:
        ro.close()
    if not row or json.loads(row[0]) != MARKER:
        fail("Markierung aus der alten DB fehlt im Dienst")

    step("4. Messung und Loops im Dienst")
    def measured():
        st = c.get("/api/v2/local/status").json()
        print("local/status:", {k: st.get(k) for k in ("enabled", "running", "last_cycle_ts", "connection_type",
                                                         "wlan_problem")}, flush=True)
        return st.get("last_cycle_ts")
    wait(measured, 120, "erster Messdurchlauf im Dienst")
    loops = c.get("/api/v2/admin/loops").json()
    print(json.dumps(loops, indent=1))
    running = {lp["name"] for lp in loops if lp["running"]}
    missing = {"local_measure", "notify_dispatch", "diagnosis", "server_ping"} - running
    if missing:
        fail(f"Loops für Messung/Alarm laufen nicht: {sorted(missing)}")

    step("5. Absturz -> Wiederanlauf durch den SCM")
    pid = service_pid() or fail("keine Dienst-PID")
    sh("taskkill", "/F", "/T", "/PID", str(pid))
    wait(lambda: (service_pid() not in (None, pid)) and api_up(), 120, "Neustart nach Absturz")
    print("neue PID:", service_pid())
    session_client()       # ui-key bleibt gleich, Tray funktioniert weiter

    step("6. Desktop-Start wird Tray-Client")
    pid_before = service_pid()
    tray = subprocess.Popen([str(EXE), "--no-browser"], cwd=str(SRC))
    time.sleep(10)
    if tray.poll() is not None:
        fail(f"Tray-Client beendet sich (Code {tray.returncode})")
    rt = json.loads((DATA / "runtime.json").read_text(encoding="utf-8"))
    if service_pid() != pid_before or not api_up():
        fail("Dienst durch Desktop-Start gestört")
    if (SRC / "netdiag.db").exists():
        fail("Desktop-Start hat eine neue DB im alten Ordner angelegt")
    print("runtime.json:", rt)
    tray.kill()

    step("7. stop/start über die EXE")
    sh(str(EXE), "service", "stop")
    if api_up():
        fail("API antwortet nach Stopp")
    sh(str(EXE), "service", "start")
    wait(api_up, 60, "API nach Start")

    step("8. Entfernen")
    sh(str(EXE), "service", "uninstall")
    code, _ = sh("sc", "query", "NightmareCatcher", check=False)
    if code != 1060:
        fail("Dienst ist noch eingerichtet")
    con = sqlite3.connect(str(SRC / "netdiag.db"))
    try:
        row = con.execute("SELECT value FROM settings WHERE key='p16_marker'").fetchone()
    finally:
        con.close()
    if not row or json.loads(row[0]) != MARKER:
        fail("Daten nicht zurück im alten Ordner")
    print("\nDienst-Rauchtest bestanden.")


if __name__ == "__main__":
    main()
