"""P15: Einrichtungsassistent (Zustand, Endpunkte), Fenster-Start mit Rückfall auf den Browser."""
import io
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
FAKE = str(HERE / "fake_window.py")


def _local(app, headers=None):
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000), headers=headers or {})


# --- Zustand des Assistenten ------------------------------------------------------

def test_fresh_install_shows_wizard(nc_app, stage_local, session_header):
    caps = _local(nc_app, session_header).get("/api/v2/meta/capabilities").json()
    assert caps["setup"] == {"completed": False, "choice": None, "ts": None}
    assert caps["access"]["session"] is True
    assert caps["features"]["agents"]["local_status"] == "unavailable"
    assert caps["features"]["diagnosis"]["local_status"] == "limited"
    assert caps["ui"]["open_mode"] == "window"


def test_existing_server_install_skips_wizard(nc_app):
    # nc_db = Stufe 2 (wie eine Bestands-DB nach dem Update): kein Assistent
    caps = _local(nc_app).get("/api/v2/meta/capabilities").json()
    assert caps["setup"]["completed"] is True


def test_unifi_configured_counts_as_done(nc_app, stage_local):
    from nc.settings import store
    store.update({"unifi_controller_url": "https://192.168.1.1"})
    assert _local(nc_app).get("/api/v2/meta/capabilities").json()["setup"]["completed"] is True


def test_post_setup_needs_session(nc_app, stage_local, session_header):
    assert _local(nc_app).post("/api/v2/meta/setup", json={"completed": True}).status_code in (401, 403)
    remote = TestClient(nc_app, client=("192.168.1.50", 50000))
    assert remote.post("/api/v2/meta/setup", json={"completed": True}).status_code == 403
    c = _local(nc_app, session_header)
    r = c.post("/api/v2/meta/setup", json={"completed": True, "choice": "local"})
    assert r.status_code == 200 and r.json()["completed"] is True and r.json()["choice"] == "local"
    assert c.get("/api/v2/meta/capabilities").json()["setup"]["choice"] == "local"
    assert c.post("/api/v2/meta/setup", json={"completed": True, "choice": "quatsch"}).status_code == 422
    # zurücksetzen: Assistent erscheint wieder, obwohl gespeichert
    assert c.post("/api/v2/meta/setup", json={"completed": False}).json()["completed"] is False


def test_setup_state_not_exported(nc_app, stage_local, session_header):
    c = _local(nc_app, session_header)
    c.post("/api/v2/meta/setup", json={"completed": True, "choice": "local"})
    export = c.get("/api/v2/admin/settings/export").json()
    assert "ui_setup" not in json.dumps(export)


def test_ui_open_mode_setting(nc_app, session_header):
    c = _local(nc_app, session_header)
    assert c.put("/api/v2/admin/settings", json={"ui_open_mode": "browser"}).status_code == 200
    assert c.get("/api/v2/meta/capabilities").json()["ui"]["open_mode"] == "browser"
    assert c.put("/api/v2/admin/settings", json={"ui_open_mode": "kiosk"}).status_code == 422


def test_open_browser_endpoint(nc_app, session_header, monkeypatch):
    from nc.desktop import launcher
    monkeypatch.setattr(launcher, "_active", None)
    c = _local(nc_app, session_header)
    assert c.post("/api/v2/meta/ui/open-browser").status_code == 409        # kein Desktop-Programm
    opened = []
    launcher.UiLauncher(lambda: "http://127.0.0.1:8000/session/start?launch_token=x", open_browser=opened.append)
    try:
        assert c.post("/api/v2/meta/ui/open-browser").json() == {"success": True}
        assert opened == ["http://127.0.0.1:8000/session/start?launch_token=x"]
        assert c.get("/api/v2/meta/capabilities").json()["ui"]["desktop"] is True
        # ohne Sitzung bzw. von einem anderen Gerät (auch mit Passwort) nicht
        assert _local(nc_app).post("/api/v2/meta/ui/open-browser").status_code == 403
        remote = TestClient(nc_app, client=("192.168.1.50", 50000))
        assert remote.post("/api/v2/meta/ui/open-browser").status_code == 403
        assert len(opened) == 1
    finally:
        monkeypatch.setattr(launcher, "_active", None)


# --- Launcher (Hauptprozess) --------------------------------------------------------

def _launcher(tmp_path, monkeypatch, fake_mode, **kw):
    from nc.desktop import launcher
    monkeypatch.setenv("FAKE_MODE", fake_mode)
    log = tmp_path / "fake.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    opened = []
    n = iter(range(100))
    lch = launcher.UiLauncher(lambda: f"http://127.0.0.1:8000/session/start?launch_token=t{next(n)}",
                              command=[sys.executable, FAKE, "--window"], open_browser=opened.append,
                              register=False, **kw)
    return lch, opened, log


def _wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_window_gets_token_via_stdin_not_argv(tmp_path, monkeypatch):
    lch, opened, log = _launcher(tmp_path, monkeypatch, "ready")
    try:
        assert lch.open() == "window"
        assert _wait(lambda: lch.last_result == "window")
        first = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
        assert first["argv"] == ["--window"]                     # kein Token auf der Kommandozeile
        assert first["hello"]["url"].endswith("launch_token=t0")
        assert opened == []
        # zweites Öffnen: kein neuer Prozess, nur nach vorn holen
        assert lch.open() == "window"
        assert _wait(lambda: '"show"' in log.read_text(encoding="utf-8"))
        assert lch.window_open()
    finally:
        lch.close()
    assert '"quit"' in log.read_text(encoding="utf-8")
    assert not lch.window_open()


@pytest.mark.parametrize("mode,reason", [("fail", "no_webview2"), ("exit", "Fenster-Prozess beendet")])
def test_window_failure_falls_back_to_browser(tmp_path, monkeypatch, mode, reason):
    lch, opened, _ = _launcher(tmp_path, monkeypatch, mode)
    assert lch.open() == "window"                 # Start versucht ...
    assert _wait(lambda: opened)                  # ... dann Browser mit frischem Token
    assert lch.last_result == "browser"
    assert opened == ["http://127.0.0.1:8000/session/start?launch_token=t1"]
    # danach in dieser Sitzung gleich Browser
    assert lch.open() == "browser"
    assert len(opened) == 2


def test_window_timeout_falls_back(tmp_path, monkeypatch):
    from nc.desktop import launcher
    monkeypatch.setattr(launcher, "READY_TIMEOUT", 0.5)
    lch, opened, _ = _launcher(tmp_path, monkeypatch, "hang")
    lch.open()
    assert _wait(lambda: opened, 5)
    assert not lch.window_open()


def test_close_during_startup_opens_no_browser(tmp_path, monkeypatch):
    """Tray „Beenden“, während das Fenster noch startet: kein Browser als Ersatz (Codex)."""
    lch, opened, _ = _launcher(tmp_path, monkeypatch, "wait_quit")
    assert lch.open() == "window"
    time.sleep(0.3)
    lch.close()
    assert _wait(lambda: lch.last_result == "closed")
    time.sleep(0.2)
    assert opened == []


def test_browser_mode_and_missing_executable(tmp_path, monkeypatch):
    from nc.desktop import launcher
    lch, opened, log = _launcher(tmp_path, monkeypatch, "ready", mode=lambda: "browser")
    assert lch.open() == "browser" and len(opened) == 1 and not log.exists()
    broken = launcher.UiLauncher(lambda: "u", command=[str(tmp_path / "gibtsnicht.exe")],
                                 open_browser=opened.append, register=False)
    assert broken.open() == "browser" and len(opened) == 2
    assert launcher.UiLauncher(lambda: "u", mode=lambda: "unsinn", register=False).mode() == "window"


def test_window_command(monkeypatch):
    from nc.desktop import launcher
    assert launcher.window_command("/x/run.py") == [sys.executable, "/x/run.py", "--window"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert launcher.window_command() == [sys.executable, "--window"]


# --- Fenster-Prozess -------------------------------------------------------------------

class _Ev:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self, *a):
        return [h(*a) for h in self.handlers]


class FakeWebview:
    def __init__(self, renderer="edgechromium"):
        self.renderer = renderer
        self.calls = []

    def create_window(self, title, url, **kw):
        self.calls.append(("create", title, url, kw))
        w = type("W", (), {})()
        w.events = type("E", (), {})()
        w.events.initialized, w.events.loaded = _Ev(), _Ev()
        w.restore = lambda: self.calls.append(("restore",))
        w.show = lambda: self.calls.append(("show",))
        w.destroy = lambda: self.calls.append(("destroy",))
        self.window = w
        return w

    def start(self, func, private_mode=True):
        self.calls.append(("start", private_mode))
        if False in self.window.events.initialized.fire(self.renderer):
            return
        self.window.events.loaded.fire()
        func()


def _run_window(hello, commands="", renderer="edgechromium", platform="win32", monkeypatch=None):
    from nc.desktop import window
    if monkeypatch:
        monkeypatch.setattr(window.sys, "platform", platform)
    out = io.StringIO()
    fake = FakeWebview(renderer)
    code = window.main(io.StringIO(json.dumps(hello) + "\n" + commands), out, webview_module=fake)
    return code, out.getvalue().split(), fake


def test_window_main_ready_show_quit(monkeypatch):
    code, out, fake = _run_window({"url": "http://127.0.0.1:8000/session/start?launch_token=a", "title": "NC"},
                                  '{"cmd": "show"}\n{"cmd": "quit"}\n', monkeypatch=monkeypatch)
    assert code == 0 and out == ["ready"]
    kinds = [c[0] for c in fake.calls]
    assert kinds == ["create", "start", "restore", "show", "destroy"]
    assert fake.calls[1] == ("start", True)                 # private_mode: Cookies nur im Speicher


def test_window_main_rejects_ie_renderer(monkeypatch):
    code, out, _ = _run_window({"url": "http://127.0.0.1:8000/"}, renderer="mshtml", monkeypatch=monkeypatch)
    assert code == 3 and out[:2] == ["fail", "no_webview2"]


def test_window_main_rejects_foreign_url_and_bad_handshake(monkeypatch):
    code, out, fake = _run_window({"url": "https://example.com/"}, monkeypatch=monkeypatch)
    assert code == 3 and out == ["fail", "bad_url"] and fake.calls == []
    from nc.desktop import window
    o = io.StringIO()
    assert window.main(io.StringIO("kein json\n"), o, webview_module=FakeWebview()) == 3
    assert o.getvalue().strip() == "fail bad_handshake"


def test_window_main_without_pywebview(monkeypatch):
    from nc.desktop import window
    monkeypatch.setitem(sys.modules, "webview", None)       # import schlägt fehl
    o = io.StringIO()
    assert window.main(io.StringIO('{"url": "http://127.0.0.1:1/"}\n'), o) == 3
    assert o.getvalue().strip() == "fail no_pywebview"


def test_run_py_dispatches_window_flag():
    src = (Path(__file__).resolve().parents[2] / "server" / "run.py").read_text(encoding="utf-8")
    head = src[src.index("def main()"):]
    # vor allen Startadaptern (P16: Dienst-Verwaltung, Dienst, Desktop mit Config/DB)
    assert head.index('"--window" in sys.argv') < head.index('["service"]') < head.index("desktop.main")
    desktop_src = (Path(__file__).resolve().parents[2] / "server" / "nc" / "launch" / "desktop.py").read_text(
        encoding="utf-8")
    assert "webbrowser.open(" not in src and "webbrowser.open(" not in desktop_src   # nur noch über den Launcher
