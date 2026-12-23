"""P10-D2: Windows-Ping zählt „Zielhost nicht erreichbar“ nicht als Antwort."""
import subprocess
import types

from ncommon import ping as ping_mod

DE_UNREACHABLE = """
Ping wird ausgeführt für 192.168.1.1 mit 32 Bytes Daten:
Antwort von 192.168.1.50: Zielhost nicht erreichbar.
Antwort von 192.168.1.50: Zielhost nicht erreichbar.
Antwort von 192.168.1.50: Zielhost nicht erreichbar.
Antwort von 192.168.1.50: Zielhost nicht erreichbar.

Ping-Statistik für 192.168.1.1:
    Pakete: Gesendet = 4, Empfangen = 4, Verloren = 0
    (0% Verlust),
"""

EN_PARTIAL = """
Pinging 192.168.1.1 with 32 bytes of data:
Reply from 192.168.1.1: bytes=32 time=2ms TTL=64
Reply from 192.168.1.50: Destination host unreachable.
Reply from 192.168.1.1: bytes=32 time=4ms TTL=64
Reply from 192.168.1.50: Destination host unreachable.

Ping statistics for 192.168.1.1:
    Packets: Sent = 4, Received = 4, Lost = 0 (0% loss),
"""

DE_OK = """
Antwort von 192.168.1.1: Bytes=32 Zeit<1ms TTL=64
Antwort von 192.168.1.1: Bytes=32 Zeit=1ms TTL=64
    Pakete: Gesendet = 2, Empfangen = 2, Verloren = 0
"""


def _fake_run(text):
    def run(cmd, **kw):
        return types.SimpleNamespace(stdout=text, stderr="", returncode=0)
    return run


def _ping(monkeypatch, text, count=4):
    monkeypatch.setattr(ping_mod, "_is_windows", lambda: True)
    monkeypatch.setattr(subprocess, "run", _fake_run(text))
    return ping_mod.ping_host("192.168.1.1", count=count)


def test_windows_unreachable_de_is_total_loss(monkeypatch):
    r = _ping(monkeypatch, DE_UNREACHABLE)
    assert r["sent"] == 4
    assert r["received"] == 0
    assert r["avg_latency_ms"] is None


def test_windows_unreachable_en_partial(monkeypatch):
    r = _ping(monkeypatch, EN_PARTIAL)
    assert (r["sent"], r["received"]) == (4, 2)
    assert r["avg_latency_ms"] == 3.0


def test_windows_normal_replies_unchanged(monkeypatch):
    r = _ping(monkeypatch, DE_OK, count=2)
    assert (r["sent"], r["received"]) == (2, 2)
