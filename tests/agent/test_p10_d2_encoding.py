"""P10-D2: Ausgaben von netsh/ping/tracert in der OEM-Codepage lesen."""
import ctypes
import subprocess
import types

import pytest
import tracer
import wlan_utils
from ncommon import console
from ncommon import ping as ping_mod

from test_wlan import DE_OLD


@pytest.fixture(autouse=True)
def _fresh_cache():
    console.console_encoding.cache_clear()
    yield
    console.console_encoding.cache_clear()


def _fake_windll(monkeypatch, getoemcp):
    k32 = types.SimpleNamespace(GetOEMCP=getoemcp)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=k32), raising=False)
    monkeypatch.setattr(console.platform, "system", lambda: "Windows")


def test_console_encoding_uses_oem_codepage(monkeypatch):
    _fake_windll(monkeypatch, lambda: 437)
    assert console.console_encoding() == "cp437"


def test_console_encoding_falls_back_to_cp850(monkeypatch):
    def boom():
        raise OSError("kein kernel32")
    _fake_windll(monkeypatch, boom)
    assert console.console_encoding() == "cp850"
    console.console_encoding.cache_clear()
    _fake_windll(monkeypatch, lambda: 99999)   # unbekannte Codepage
    assert console.console_encoding() == "cp850"


def test_console_encoding_non_windows(monkeypatch):
    monkeypatch.setattr(console.platform, "system", lambda: "Linux")
    assert console.console_encoding() == "utf-8"


def _decoding_run(text, captured):
    """Wie subprocess.run: netsh liefert cp850-Bytes, dekodiert wird mit dem übergebenen Codec."""
    def run(cmd, **kw):
        captured.append(kw.get("encoding"))
        out = text.encode("cp850").decode(kw.get("encoding") or "cp1252", errors="replace")
        return types.SimpleNamespace(stdout=out, stderr="", returncode=0)
    return run


def test_netsh_decoded_with_oem_codepage(monkeypatch):
    captured = []
    monkeypatch.setattr(wlan_utils.platform, "system", lambda: "Windows")
    monkeypatch.setattr(wlan_utils, "console_encoding", lambda: "cp850")
    monkeypatch.setattr(wlan_utils.subprocess, "run", _decoding_run(DE_OLD, captured))
    info = wlan_utils.get_wlan_info()
    assert captured == ["cp850"]
    assert info["tx_rate_mbps"] == 130.0 and info["rx_rate_mbps"] == 144.4


@pytest.mark.parametrize("codec", ["cp1252", "ascii"])
def test_transmit_rate_regex_tolerates_broken_umlaut(codec):
    garbled = DE_OLD.encode("cp850").decode(codec, errors="replace")
    assert "Übertragungsrate" not in garbled
    info, _ = wlan_utils.parse_netsh(garbled)
    assert info["tx_rate_mbps"] == 130.0


def test_ping_and_tracert_pass_console_encoding(monkeypatch):
    captured = []

    def run(cmd, **kw):
        captured.append(kw.get("encoding"))
        return types.SimpleNamespace(stdout="", stderr="", returncode=1)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(ping_mod, "console_encoding", lambda: "cp850")
    monkeypatch.setattr(tracer, "console_encoding", lambda: "cp850")
    ping_mod.ping_host("192.168.1.1", count=1)
    ping_mod.ping_once("192.168.1.1")
    ping_mod.traceroute("192.168.1.1")
    tracer.run_traceroute("192.168.1.1")
    assert captured == ["cp850"] * 4
