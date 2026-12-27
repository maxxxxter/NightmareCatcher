"""P16: Datenordner je Startart und Umzug bestehender Daten."""
import sqlite3
import sys
import types
from pathlib import Path

import pytest
import yaml

from nc.launch import migrate, paths


def test_service_uses_programdata():
    env = {"ProgramData": r"C:\ProgramData"}
    assert paths.data_dir(paths.MODE_SERVICE, env=env) == Path(r"C:\ProgramData") / "NightmareCatcher"


def test_override_wins_for_both(tmp_path):
    env = {"NC_DATA_DIR": str(tmp_path), "ProgramData": "x"}
    assert paths.data_dir(paths.MODE_SERVICE, env=env) == tmp_path
    assert paths.data_dir(paths.MODE_DESKTOP, env=env) == tmp_path


def test_desktop_source_uses_cwd(tmp_path):
    assert paths.data_dir(paths.MODE_DESKTOP, env={}, cwd=tmp_path) == tmp_path


def test_desktop_exe_uses_exe_dir(tmp_path, monkeypatch):
    # Autostart über den Run-Key startet oft in System32: die EXE nutzt ihren eigenen Ordner.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "NightmareCatcher-Server.exe"))
    assert paths.data_dir(paths.MODE_DESKTOP, env={}, cwd=Path("/somewhere/else")) == tmp_path.resolve()


def _make_db(path: Path, marker: str, keep_open=False):
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT OR REPLACE INTO settings VALUES ('marker', ?)", (marker,))
    con.commit()
    if keep_open:
        return con
    con.close()
    return None


def _marker(path: Path):
    con = sqlite3.connect(str(path))
    try:
        return con.execute("SELECT value FROM settings WHERE key='marker'").fetchone()[0]
    finally:
        con.close()


def test_migrate_copies_db_and_config_and_retires_source(tmp_path):
    src, dst = tmp_path / "desktop", tmp_path / "ProgramData" / "NightmareCatcher"
    src.mkdir()
    (src / "config.yaml").write_text(yaml.safe_dump({"server": {"port": 8123}}))
    con = _make_db(src / "netdiag.db", "alt", keep_open=True)   # WAL mit offener Verbindung
    try:
        res = migrate.migrate_into(src, dst)
    finally:
        con.close()
    assert res.copied_db and res.copied_config
    assert _marker(dst / "netdiag.db") == "alt"
    assert (dst / "config.yaml").read_text() == (src / "config.yaml").read_text()
    assert not (src / "netdiag.db").exists()
    assert (src / "netdiag.db.im-dienst").exists()
    assert "Windows-Dienst" in (src / migrate.NOTE_NAME).read_text(encoding="utf-8")


def test_migrate_follows_configured_db_path(tmp_path):
    src, dst = tmp_path / "desktop", tmp_path / "data"
    (src / "sub").mkdir(parents=True)
    (src / "config.yaml").write_text(yaml.safe_dump({"database": {"path": "sub/meine.db"}}))
    _make_db(src / "sub" / "meine.db", "rel")
    res = migrate.migrate_into(src, dst)
    assert res.copied_db and _marker(dst / "netdiag.db") == "rel"

    other = tmp_path / "abs.db"
    _make_db(other, "abs")
    src2 = tmp_path / "desktop2"
    src2.mkdir()
    (src2 / "config.yaml").write_text(yaml.safe_dump({"database": {"path": str(other)}}))
    res2 = migrate.migrate_into(src2, tmp_path / "data2")
    assert res2.copied_db and _marker(tmp_path / "data2" / "netdiag.db") == "abs"


def test_migrate_never_overwrites_existing_target(tmp_path):
    src, dst = tmp_path / "desktop", tmp_path / "data"
    src.mkdir()
    dst.mkdir()
    _make_db(src / "netdiag.db", "neu")
    _make_db(dst / "netdiag.db", "dienst")
    res = migrate.migrate_into(src, dst)
    assert not res.copied_db
    assert _marker(dst / "netdiag.db") == "dienst"
    assert (src / "netdiag.db").exists()           # Quelle unangetastet


def test_migrate_without_source(tmp_path):
    res = migrate.migrate_into(None, tmp_path / "d")
    assert not res.copied_db and res.notes
    res = migrate.migrate_into(tmp_path / "leer", tmp_path / "d2")
    assert not res.copied_db and "Keine Datenbank" in res.notes[0]


def test_restore_and_undo(tmp_path):
    src, dst = tmp_path / "desktop", tmp_path / "data"
    src.mkdir()
    _make_db(src / "netdiag.db", "alt")
    migrate.migrate_into(src, dst)
    _make_db(dst / "netdiag.db", "im-dienst-geändert")
    back = migrate.restore(dst, src)
    assert back == src / "netdiag.db"
    assert _marker(src / "netdiag.db") == "im-dienst-geändert"
    assert not (src / "netdiag.db.im-dienst").exists()
    assert not (src / migrate.NOTE_NAME).exists()
    assert (dst / "netdiag.db").exists()           # Kopie bleibt als Sicherung

    src3 = tmp_path / "d3"
    src3.mkdir()
    _make_db(src3 / "netdiag.db", "x")
    migrate.migrate_into(src3, tmp_path / "t3")
    migrate.undo_retire(src3 / "netdiag.db")
    assert _marker(src3 / "netdiag.db") == "x" and not (src3 / migrate.NOTE_NAME).exists()


def test_tray_client_does_not_open_log_in_protected_exe_dir(tmp_path, monkeypatch):
    """Tray-Client aus %ProgramFiles%: kein Schreibversuch im EXE-Ordner, Log im Nutzerprofil."""
    from nc.launch import core, desktop
    exe_dir = tmp_path / "Program Files" / "NightmareCatcher"
    exe_dir.mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "NightmareCatcher-Server.exe"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("NC_DATA_DIR", raising=False)
    monkeypatch.setattr(desktop, "service_installed", lambda: True)
    started = []
    monkeypatch.setattr(desktop.TrayClient, "run", lambda self: started.append(True))
    opened = []
    monkeypatch.setattr(core, "redirect_output_to_log", lambda d, fallback=False: opened.append(Path(d)))
    monkeypatch.setattr(desktop, "redirect_output_to_log", lambda d, fallback=False: opened.append(Path(d)))
    desktop.main(["--no-browser"])
    assert started == [True]
    assert opened == [tmp_path / "local" / "NightmareCatcher"]


def test_log_fallback_when_dir_not_writable(tmp_path, monkeypatch):
    from nc.launch import core
    ro = tmp_path / "keinordner"          # eine Datei statt eines Ordners: Öffnen scheitert auch als root
    ro.write_text("x")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(sys, "stdout", None)
    try:
        core.redirect_output_to_log(ro, fallback=True)
        print("hallo")
        sys.stdout.flush()
    finally:
        out = sys.stdout
    assert (tmp_path / "local" / "NightmareCatcher" / paths.LOG_NAME).read_text(encoding="utf-8").strip() == "hallo"
    out.close()


def _crashed_wal_db(path: Path):
    """DB mit bestätigter Transaktion nur im WAL (Prozess ohne sauberes Schließen beendet)."""
    import subprocess
    code = ("import sqlite3, os, sys; c = sqlite3.connect(sys.argv[1]); c.execute('PRAGMA journal_mode=WAL');"
            "c.execute('PRAGMA wal_autocheckpoint=0');"
            "c.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)');"
            "c.execute(\"INSERT INTO settings VALUES ('marker', 'nur-im-wal')\"); c.commit(); os._exit(0)")
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    assert Path(str(path) + "-wal").stat().st_size > 0


@pytest.mark.parametrize("checkpoint_works", [True, False])
def test_rollback_keeps_wal_data(tmp_path, monkeypatch, checkpoint_works):
    src, dst = tmp_path / "desktop", tmp_path / "data"
    src.mkdir()
    _crashed_wal_db(src / "netdiag.db")
    if not checkpoint_works:
        monkeypatch.setattr(migrate, "_checkpoint", lambda db: None)   # z. B. DB gesperrt
    migrate.migrate_into(src, dst)
    assert _marker(dst / "netdiag.db") == "nur-im-wal"
    migrate.undo_retire(src / "netdiag.db")                            # Einrichten gescheitert
    assert _marker(src / "netdiag.db") == "nur-im-wal"


def test_desktop_without_tray_survives_failed_handover(tmp_path, monkeypatch):
    import threading
    import time as _time
    from nc.launch import desktop

    class FakeRunner:
        instances = []

        def __init__(self, mode, data_dir):
            self.stopped = threading.Event()
            self.finished = threading.Event()
            self.finished.set()
            self.closed_before_finished = False
            self.cfg = types.SimpleNamespace(database=types.SimpleNamespace(path=str(data_dir / "anders.db")))
            self.config_path = str(data_dir / "eigene.yaml")
            FakeRunner.instances.append(self)

        def prepare(self):
            pass

        def serve(self):
            self.finished.clear()
            self.stopped.wait()
            _time.sleep(0.3)                 # Lifespan-Aufräumen (Mess-Schleifen) dauert
            self.finished.set()

        def wait_finished(self, timeout=20.0):
            return self.finished.wait(timeout)

        def stop(self):
            self.stopped.set()

        def close(self):
            if not self.finished.is_set():
                self.closed_before_finished = True

    monkeypatch.setattr(desktop, "CoreRunner", FakeRunner)
    monkeypatch.setattr(desktop.elevate, "is_windows", lambda: False)
    seen = []
    monkeypatch.setattr(desktop.elevate, "run_elevated",
                        lambda args, wait_seconds=None: seen.append(list(args)))   # UAC abgelehnt -> None
    (tmp_path / "eigene.yaml").write_text("{}")
    app = desktop.DesktopApp(["--no-tray", "--no-browser"], tmp_path)
    t = threading.Thread(target=app.run, daemon=True)
    t.start()
    _time.sleep(0.2)
    assert app.handover_to_service() is False
    assert not FakeRunner.instances[0].closed_before_finished   # DB erst nach serve()-Ende zu
    # Einrichtung bekommt die tatsächlich genutzte DB und config (NETDIAG_CONFIG)
    assert seen and seen[0][seen[0].index("--from-db") + 1] == str((tmp_path / "anders.db").resolve())
    assert seen[0][seen[0].index("--from-config") + 1] == str((tmp_path / "eigene.yaml").resolve())
    _time.sleep(0.3)
    assert t.is_alive() and len(FakeRunner.instances) == 2      # Ersatzkern läuft, Prozess lebt
    FakeRunner.instances[-1].stop()
    t.join(3)
    assert not t.is_alive()


def test_handover_starts_no_core_while_installer_still_runs(tmp_path, monkeypatch):
    """Wartezeit abgelaufen, Einrichter läuft noch: kein Ersatzkern auf der alten DB (Codex-Fund)."""
    import threading
    import time as _time
    from nc.launch import desktop

    class FakeRunner:
        instances = []

        def __init__(self, mode, data_dir):
            self.stopped = threading.Event()
            self.finished = threading.Event()
            self.finished.set()
            self.closed_before_finished = False
            self.cfg = types.SimpleNamespace(database=types.SimpleNamespace(path=str(data_dir / "anders.db")))
            self.config_path = str(data_dir / "eigene.yaml")
            FakeRunner.instances.append(self)

        def prepare(self):
            pass

        def serve(self):
            self.finished.clear()
            self.stopped.wait()
            _time.sleep(0.3)                 # Lifespan-Aufräumen (Mess-Schleifen) dauert
            self.finished.set()

        def wait_finished(self, timeout=20.0):
            return self.finished.wait(timeout)

        def stop(self):
            self.stopped.set()

        def close(self):
            if not self.finished.is_set():
                self.closed_before_finished = True

    monkeypatch.setattr(desktop, "CoreRunner", FakeRunner)
    monkeypatch.setattr(desktop.elevate, "is_windows", lambda: False)
    seen = []
    monkeypatch.setattr(desktop.elevate, "run_elevated",
                        lambda args, wait_seconds=None: seen.append(list(args)) or desktop.elevate.STILL_RUNNING)
    (tmp_path / "eigene.yaml").write_text("{}")
    app = desktop.DesktopApp(["--no-tray", "--no-browser"], tmp_path)
    t = threading.Thread(target=app.run, daemon=True)
    t.start()
    _time.sleep(0.2)
    assert app.handover_to_service() is False
    assert not FakeRunner.instances[0].closed_before_finished   # DB erst nach serve()-Ende zu
    t.join(3)
    assert len(FakeRunner.instances) == 1 and not t.is_alive()   # kein Ersatzkern, Prozess endet


def test_core_runner_finished_event_tracks_serve(tmp_path):
    from nc.launch import core
    r = core.CoreRunner(paths.MODE_DESKTOP, tmp_path, str(tmp_path / "x.yaml"))
    assert r.wait_finished(0)                         # nie gestartet: sofort fertig


def test_migrate_uses_explicit_db_and_config(tmp_path):
    src, dst = tmp_path / "desktop", tmp_path / "data"
    src.mkdir()
    elsewhere = tmp_path / "woanders"
    elsewhere.mkdir()
    _make_db(elsewhere / "echt.db", "netdiag-config")
    cfg = elsewhere / "meine.yaml"
    cfg.write_text(yaml.safe_dump({"server": {"port": 8111}}))
    res = migrate.migrate_into(src, dst, source_db=elsewhere / "echt.db", source_config=cfg)
    assert res.copied_db and res.copied_config
    assert _marker(dst / "netdiag.db") == "netdiag-config"
    assert "8111" in (dst / "config.yaml").read_text()
    assert (elsewhere / "echt.db.im-dienst").exists()


def test_tray_client_spawns_no_window_when_service_login_fails(monkeypatch):
    """Schlägt die Anmeldung beim Dienst fehl, startet kein Fenster-Prozess (Codex-Fund)."""
    from nc.desktop import launcher as launcher_mod
    from nc.launch import desktop, uikey
    spawned = []
    monkeypatch.setattr(launcher_mod.subprocess, "Popen", lambda *a, **k: spawned.append(a) or None)

    def fail(_d):
        raise uikey.LaunchError("Dienst gestoppt")
    monkeypatch.setattr(uikey, "launch_url_from", fail)
    monkeypatch.setattr(desktop.winservice, "query_state", lambda: "stopped")
    client = desktop.TrayClient([])
    notes = []
    monkeypatch.setattr(client, "_notify", notes.append)
    client.open_ui()
    assert spawned == [] and notes and "nicht erreichbar" in notes[0]


def test_tray_client_uses_prefetched_url_once(monkeypatch):
    from nc.launch import desktop, uikey
    urls = iter(["http://127.0.0.1:1/a", "http://127.0.0.1:1/b"])
    monkeypatch.setattr(uikey, "launch_url_from", lambda _d: next(urls))
    client = desktop.TrayClient(["--browser"])
    seen = []
    monkeypatch.setattr(client.launcher, "open", lambda mode=None: seen.append(client.launcher._launch_url()))
    client.open_ui()
    assert seen == ["http://127.0.0.1:1/a"]
    assert client._launch_url() == "http://127.0.0.1:1/b"   # danach frisch geholt


def test_relative_override_is_absolute(tmp_path):
    """NC_DATA_DIR=data: absolut zum Startordner, damit chdir nicht data/data ergibt (Codex-Fund)."""
    d = paths.data_dir(paths.MODE_DESKTOP, env={"NC_DATA_DIR": "data"}, cwd=tmp_path)
    assert d.is_absolute() and d == (tmp_path / "data").resolve()


def test_frozen_desktop_creates_new_override_dir(tmp_path, monkeypatch):
    from nc.launch import desktop
    target = tmp_path / "neu" / "daten"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("NC_DATA_DIR", "neu/daten")
    monkeypatch.setattr(desktop, "service_installed", lambda: False)
    monkeypatch.setattr(desktop, "redirect_output_to_log", lambda d, fallback=False: None)
    seen = []
    monkeypatch.setattr(desktop.DesktopApp, "__init__", lambda self, argv, d: seen.append(d))
    monkeypatch.setattr(desktop.DesktopApp, "run", lambda self: None)
    desktop.main([])
    assert seen == [target.resolve()] and target.is_dir()
