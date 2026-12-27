"""P13: Agent-Seite der Kopplung (Adresse, mDNS-Eintrag, Code einlösen, Vorgaben vom Server)."""
import ipaddress
import sys

import pytest

import agent as agent_mod
import pairing
from agent import AgentCore, build_targets
from conftest import make_cfg
from test_agent_core import WLAN, fake_ping


@pytest.fixture(autouse=True)
def _reset_server_pairing():
    yield
    try:
        from nc.core import pairing as srv
        srv.reset()
    except Exception:
        pass


# --- Adresse ------------------------------------------------------------------

@pytest.mark.parametrize("text,url", [
    ("192.168.1.78", "http://192.168.1.78:8000"),
    ("192.168.1.78:9000", "http://192.168.1.78:9000"),
    ("http://server/", "http://server:8000"),
    ("https://nc.local/x", "https://nc.local:443"),
    (" server.fritz.box ", "http://server.fritz.box:8000"),
])
def test_normalize_url(text, url):
    assert pairing.normalize_url(text) == url


@pytest.mark.parametrize("text", ["", "   ", "ftp://x", "http://:80", "host:99999"])
def test_normalize_url_rejects(text):
    with pytest.raises(pairing.PairError):
        pairing.normalize_url(text)


# --- mDNS-Eintrag ---------------------------------------------------------------

class _Info:
    def __init__(self, props, addrs=("192.168.1.78",), port=8000, name="NightmareCatcher PC._nightmarecatcher._tcp.local."):
        self.properties = props
        self.addresses = [ipaddress.ip_address(a).packed for a in addrs]
        self.port = port
        self.name = name


def test_service_entry():
    e = pairing._service_entry(_Info({b"app": b"NightmareCatcher", b"name": b"SERVER-PC", b"version": b"2.1.0"}))
    assert e == {"name": "SERVER-PC", "url": "http://192.168.1.78:8000", "addresses": ["192.168.1.78"],
                 "version": "2.1.0", "port": 8000}
    assert pairing._service_entry(_Info({b"app": b"Anderes"})) is None
    assert pairing._service_entry(_Info({}, addrs=("fe80::1",))) is None


def test_discover_without_zeroconf(monkeypatch):
    monkeypatch.setitem(sys.modules, "zeroconf", None)
    assert pairing.discover(timeout=0.1) == []


def test_clean_config():
    assert pairing.clean_config(None) is None
    assert pairing.clean_config({"report_interval_seconds": 1, "ping_count": 99, "internet": ["9.9.9.9", ""],
                                 "gateway": "10.0.0.1", "traceroute_on_anomaly": 0, "x": 1}) == {
        "report_interval_seconds": 5, "ping_count": 30, "internet": ["9.9.9.9"], "gateway": "10.0.0.1",
        "traceroute_on_anomaly": False}
    assert pairing.clean_config({"ping_count": "viel"}) is None


# --- gegen den echten Server ------------------------------------------------------

URL = "http://testserver"


def _code(local):
    return local.post("/api/v2/admin/pairing/code").json()["pairing"]["code"]


def test_pair_end_to_end(clients, agent_settings_tmp, monkeypatch):
    remote, local = clients
    from nc.settings import store
    store.update({"agent_report_interval_seconds": 20, "loss_percent_warn": 3.0, "ping_target_local": "192.168.7.1"})
    agent_settings_tmp.init()
    info = pairing.server_info(remote, URL)
    assert info["pairing_open"] is False
    data = pairing.claim(remote, URL, _code(local), "PC-Test", "nc1-test", "EG", "2.1.0")
    agent_settings_tmp.save_pairing(URL, data["agent_token"], data["server_name"], data["agent_id"], data["config"])

    s = agent_settings_tmp.load()
    assert agent_settings_tmp.is_paired(s) and s["pairing"]["agent_id"] == data["agent_id"]
    cfg = agent_settings_tmp.to_agent_cfg(s)
    assert cfg["agent"]["paired"] is True
    assert cfg["agent"]["report_interval_seconds"] == 20
    assert cfg["targets"]["gateway"] == "192.168.7.1"
    assert cfg["anomaly"]["loss_percent_trigger"] == 3.0
    assert cfg["agent"]["agent_token"] == data["agent_token"]

    # Messen und melden mit dem eigenen Token
    monkeypatch.setattr(agent_mod, "ping_host", fake_ping({}))
    cfg["agent"]["server_url"] = URL
    core = AgentCore(cfg, build_targets(cfg), remote, wlan_fn=lambda: WLAN, mac_fn=lambda: None)
    try:
        core.cycle()
        assert core.status["server"] == "ok" and core.status["paired"] is True
        # Am Server entfernt: Token abgelehnt, Status sagt "neu koppeln"
        agent_id = data["agent_id"]
        assert local.delete(f"/api/v2/admin/pairing/agents/{agent_id}").status_code == 200
        store.update({"agent_token": "anderes"})    # Empfang nicht mehr offen
        core.cycle()
        assert core.status["server"] == "auth"
        assert "koppeln" in core.status["server_detail"]
    finally:
        core.close()

    agent_settings_tmp.unpair()
    s = agent_settings_tmp.load()
    assert not agent_settings_tmp.is_paired(s) and s["agent_token"] == "" and s["server_config"] is None


def test_wrong_code_and_stage_local_messages(clients, stage_local):
    remote, local = clients
    with pytest.raises(pairing.PairError, match="Server-Modul"):
        pairing.server_info(local, "http://127.0.0.1:8000")


def test_wrong_code(clients):
    remote, local = clients
    _code(local)
    with pytest.raises(pairing.PairError, match="stimmt nicht"):
        pairing.claim(remote, URL, "000000", "PC", None)


def test_claim_rejects_short_code_locally(clients):
    remote, _ = clients
    with pytest.raises(pairing.PairError, match="6 Ziffern"):
        pairing.claim(remote, URL, "123", "PC")


def test_not_a_nightmarecatcher():
    import httpx

    def handler(request):
        return httpx.Response(200, json={"hello": "world"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(pairing.PairError, match="kein NightmareCatcher"):
            pairing.server_info(c, "http://x:8000")

    def old(request):
        return httpx.Response(404, json={"detail": "Not Found"})
    with httpx.Client(transport=httpx.MockTransport(old)) as c:
        with pytest.raises(pairing.PairError, match="älterer"):
            pairing.server_info(c, "http://x:8000")


# --- Vorgaben im laufenden Agenten -----------------------------------------------

def test_apply_and_refresh_server_config(clients, monkeypatch):
    remote, local = clients
    from nc.settings import store
    data = pairing.claim(remote, URL, _code(local), "PC-Test", "nc1-x")
    cfg = make_cfg(server_url=URL, agent_token=data["agent_token"], paired=True)
    seen = []
    core = AgentCore(cfg, build_targets(cfg), remote, wlan_fn=lambda: WLAN, mac_fn=lambda: None,
                     on_config=seen.append)
    try:
        assert core.maybe_refresh_config() is False          # gerade erst gestartet
        store.update({"ping_target_internet": "9.9.9.9", "agent_report_interval_seconds": 45, "jitter_ms_warn": 22.0})
        assert core.maybe_refresh_config(now=core._config_checked + agent_mod.CONFIG_REFRESH_SECONDS + 1) is True
        assert core.interval() == 45.0
        assert [ip for _, ip in core.targets] == ["192.168.1.1", "9.9.9.9"]
        assert core.cfg["anomaly"]["jitter_ms_trigger"] == 22.0
        assert seen and seen[-1]["internet"] == ["9.9.9.9"]
        assert core.apply_server_config(seen[-1]) is False   # nichts Neues
    finally:
        core.close()


def test_unpaired_agent_does_not_fetch(cfg):
    class Boom:
        def get(self, *a, **k):
            raise AssertionError("darf nicht abfragen")
    core = AgentCore(cfg, build_targets(cfg), Boom(), wlan_fn=lambda: None, mac_fn=lambda: None)
    try:
        assert core.maybe_refresh_config(now=10 ** 10) is False
    finally:
        core.close()


def test_needs_pairing_on_first_start(agent_settings_tmp):
    pytest.importorskip("tkinter")
    import agent_gui
    agent_settings_tmp.init()
    assert agent_gui.needs_pairing(agent_settings_tmp.load()) is True
    agent_settings_tmp.save({"server_url": "http://10.0.0.5:8000"})
    assert agent_gui.needs_pairing(agent_settings_tmp.load()) is False


def test_status_view_paired_lines():
    import status_view
    rows = dict((k, v) for k, v, _ in status_view.server_lines({"paired": True, "server": "auth"}))
    assert "neu koppeln" in rows["Status"] and "Kopplung" in rows


def test_pair_dialog_and_paired_settings_build(agent_settings_tmp, monkeypatch):
    import os
    tk = pytest.importorskip("tkinter")
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("kein Bildschirm (DISPLAY)")
    import agent_gui
    agent_settings_tmp.init()
    monkeypatch.setattr(agent_gui.pairing, "discover",
                        lambda timeout=3.0: [{"name": "SERVER", "url": "http://192.168.1.78:8000",
                                              "addresses": ["192.168.1.78"], "version": "2.1.0", "port": 8000}])
    monkeypatch.setattr(agent_gui.AgentGUI, "_setup_tray", lambda self: None)
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"Tk nicht startbar: {e}")
    try:
        gui = agent_gui.AgentGUI(root)
        paired = []
        dlg = agent_gui.PairDialog(root, gui.p, on_paired=paired.append)
        import time
        deadline = time.time() + 3
        while time.time() < deadline and not dlg.url_var.get():
            root.update()
            time.sleep(0.05)
        assert dlg.url_var.get() == "http://192.168.1.78:8000"
        dlg.url_var.set("ftp://kaputt")
        dlg.pair()
        assert "ungültig" in dlg.msg.cget("text")
        dlg.destroy()

        agent_settings_tmp.save_pairing("http://192.168.1.78:8000", "tok", "SERVER", "a1",
                                        {"report_interval_seconds": 30, "gateway": "10.0.0.1"})
        sd = agent_gui.SettingsDialog(root, gui.p, on_saved=lambda: None)
        root.update()
        assert sd.paired is True
        sd.vars["floor"].set("1.OG")
        sd._save()
        s = agent_settings_tmp.load()
        assert s["floor"] == "1.OG" and s["agent_token"] == "tok"
        assert agent_settings_tmp.to_agent_cfg(s)["agent"]["report_interval_seconds"] == 30
    finally:
        root.destroy()
