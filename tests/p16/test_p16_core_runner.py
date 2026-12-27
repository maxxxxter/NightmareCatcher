"""P16: CoreRunner (gemeinsamer Kern) als echter Server im Thread, Start-Adresse aus anderem 'Prozess'."""
import socket
import threading

import httpx
import pytest
import yaml


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def core_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NC_NO_LOOPS", "1")
    monkeypatch.delenv("NETDIAG_CONFIG", raising=False)
    port = _free_port()
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"server": {"host": "127.0.0.1", "port": port},
                                                          "database": {"path": "/nicht/erreichbar/alt.db"}}))
    yield tmp_path, port
    from nc import db
    from nc.core import runtime
    from nc.settings import store
    db.close()
    store.invalidate_cache()
    runtime.reset()


def test_service_core_serves_and_stops(core_env, monkeypatch):
    data_dir, port = core_env
    monkeypatch.delenv("NC_DATA_DIR", raising=False)
    from nc.launch import uikey
    from nc.launch.core import CoreRunner
    runner = CoreRunner(mode="service", data_dir=data_dir)
    runner.prepare()
    # Dienst nimmt immer die DB im eigenen Datenordner (alte config.yaml zeigt woanders hin).
    assert runner.cfg.database.path == str(data_dir / "netdiag.db")
    assert (data_dir / "ui-key").exists()
    assert uikey.read_runtime(data_dir)["port"] == port
    t = threading.Thread(target=runner.serve, daemon=True)
    t.start()
    assert runner.started.wait(15)
    assert not runner.finished.is_set()

    # Wie Tray/Fenster: Start-Adresse holen, Sitzung öffnen, API nutzen.
    url = uikey.launch_url_from(data_dir)
    with httpx.Client(trust_env=False, follow_redirects=False) as c:
        r = c.get(url)
        assert r.status_code == 303
        cookie = r.headers["set-cookie"].split(";")[0]
        r = c.get(f"http://127.0.0.1:{port}/api/v2/admin/service", headers={"Cookie": cookie})
        assert r.status_code == 200 and r.json()["mode"] == "service"
        assert r.json()["data_dir"] == str(data_dir)

    runner.stop()
    assert runner.wait_finished(15)                  # auch ohne join (serve im Haupt-Thread)
    t.join(15)
    assert not t.is_alive()
    runner.close()
    assert uikey.read_runtime(data_dir) is None
    assert (data_dir / "netdiag.db").exists()


def test_launch_error_when_not_running(tmp_path):
    from nc.launch import uikey
    with pytest.raises(uikey.LaunchError):
        uikey.launch_url_from(tmp_path)
    uikey.ensure_key(tmp_path)
    (tmp_path / "runtime.json").write_text('{"port": %d}' % _free_port())
    with pytest.raises(uikey.LaunchError):
        uikey.launch_url_from(tmp_path, timeout=1)


def test_service_stop_during_prepare_is_kept(tmp_path, monkeypatch):
    """Stopp, während der Kern noch vorbereitet: serve() endet sofort, kein Hängen (Codex-Fund)."""
    import threading as _th
    import types as _types

    from nc.launch import core, winservice

    svc = _types.SimpleNamespace(runner=None, stop_requested=False)

    class FakeRunner:
        def __init__(self, mode, data_dir):
            self._quit = _th.Event()
            self.failed = None
            self.served = False

        def prepare(self):
            svc.stop_requested = True           # wie SvcStop mitten in prepare()
            if svc.runner is not None:
                svc.runner.stop()

        def stop(self):
            self._quit.set()

        def serve(self):
            self.served = not self._quit.is_set()

        def close(self):
            pass

    monkeypatch.setenv("NC_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "CoreRunner", FakeRunner)
    monkeypatch.setattr(core, "redirect_output_to_log", lambda d, fallback=False: None)
    t = _th.Thread(target=winservice.run_service_core, args=(svc,), daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive()
    assert svc.runner._quit.is_set() and svc.runner.served is False
