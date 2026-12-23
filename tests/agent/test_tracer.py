"""F2: Traceroute-Ausgaben in das Hop-Format des Vertrags wandeln."""
import pytest

import tracer

WIN_DE = """
Routenverfolgung zu 1.1.1.1 über maximal 20 Hops

  1    <1 ms    <1 ms    <1 ms  192.168.1.1
  2     8 ms     7 ms     9 ms  100.64.0.1
  3     *        *        *     Zeitüberschreitung der Anforderung.
  4    12 ms     *       13 ms  1.1.1.1

Ablaufverfolgung beendet.
"""

WIN_EN_NAMES = """
Tracing route to one.one.one.one [1.1.1.1]
over a maximum of 30 hops:

  1     1 ms     1 ms    <1 ms  unifi.localdomain [192.168.1.1]
  2     *        *        *     Request timed out.
  3    14 ms    13 ms    15 ms  one.one.one.one [1.1.1.1]

Trace complete.
"""

LINUX = """traceroute to 1.1.1.1 (1.1.1.1), 20 hops max, 60 byte packets
 1  192.168.1.1  0.512 ms  0.433 ms  0.401 ms
 2  * * *
 3  10.0.0.1  5.104 ms 10.0.0.2  6.201 ms  5.912 ms
 4  1.1.1.1  12.0 ms !H  * 11.5 ms
"""


def test_windows_german():
    hops = tracer.parse_traceroute(WIN_DE)
    assert [h["hop"] for h in hops] == [1, 2, 3, 4]
    assert hops[0] == {"hop": 1, "ip": "192.168.1.1", "host": None, "rtt_ms": [0.5, 0.5, 0.5]}
    assert hops[1]["rtt_ms"] == [8.0, 7.0, 9.0]
    assert hops[2] == {"hop": 3, "ip": None, "host": None, "rtt_ms": [None, None, None]}
    assert hops[3]["ip"] == "1.1.1.1" and hops[3]["rtt_ms"] == [12.0, None, 13.0]


def test_windows_english_with_hostnames():
    hops = tracer.parse_traceroute(WIN_EN_NAMES)
    assert hops[0]["ip"] == "192.168.1.1" and hops[0]["host"] == "unifi.localdomain"
    assert hops[0]["rtt_ms"] == [1.0, 1.0, 0.5]
    assert hops[1]["ip"] is None
    assert hops[2]["host"] == "one.one.one.one" and hops[2]["ip"] == "1.1.1.1"


def test_linux():
    hops = tracer.parse_traceroute(LINUX)
    assert hops[0] == {"hop": 1, "ip": "192.168.1.1", "host": None, "rtt_ms": [0.512, 0.433, 0.401]}
    assert hops[1]["ip"] is None and hops[1]["rtt_ms"] == [None, None, None]
    assert hops[2]["ip"] == "10.0.0.1" and hops[2]["rtt_ms"] == [5.104, 6.201, 5.912]
    assert hops[3]["ip"] == "1.1.1.1" and hops[3]["rtt_ms"] == [12.0, None, 11.5]


def test_hops_fit_contract_model():
    """Die Hops müssen ohne Umweg in TracerouteIn passen."""
    from nc.api.models import TracerouteIn
    for text in (WIN_DE, WIN_EN_NAMES, LINUX):
        TracerouteIn(device_name="PC", target="1.1.1.1", hops=tracer.parse_traceroute(text))


def test_garbage_and_limits():
    assert tracer.parse_traceroute("") == []
    assert tracer.parse_traceroute("Traceroute fehlgeschlagen: kein Netz") == []
    many = "\n".join(f" {i}  10.0.0.{i % 250}  1.0 ms" for i in range(1, 80))
    assert len(tracer.parse_traceroute(many)) <= 64


@pytest.mark.parametrize("target", ["1.1.1.1", "2606:4700:4700::1111", "one.one.one.one", "nas", "router-1.lan"])
def test_valid_targets(target):
    assert tracer.is_valid_target(target)


@pytest.mark.parametrize("target", ["", "-w 99 1.1.1.1", "--help", "a b", "1.1.1.1;calc", "x" * 300, "a..b", None, 5])
def test_invalid_targets(target):
    assert not tracer.is_valid_target(target)


def test_run_traceroute_rejects_bad_target_without_subprocess(monkeypatch):
    monkeypatch.setattr(tracer.subprocess, "run", lambda *a, **k: pytest.fail("darf nicht laufen"))
    with pytest.raises(ValueError):
        tracer.run_traceroute("-h")


def test_run_traceroute_commands(monkeypatch):
    seen = []

    class Proc:
        stdout = WIN_DE

    monkeypatch.setattr(tracer.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or Proc())
    monkeypatch.setattr(tracer.platform, "system", lambda: "Windows")
    assert len(tracer.trace("1.1.1.1", max_hops=99)) == 4
    assert seen[-1] == ["tracert", "-d", "-h", "64", "-w", "1000", "1.1.1.1"]
    monkeypatch.setattr(tracer.platform, "system", lambda: "Linux")
    tracer.trace("1.1.1.1")
    assert seen[-1][:2] == ["traceroute", "-n"]


def test_summarize():
    hops = tracer.parse_traceroute(WIN_DE)
    text = tracer.summarize(hops, "1.1.1.1")
    assert "4 Hops" in text and "Ziel erreicht" in text and "1 ohne Antwort" in text
    assert tracer.summarize([], "1.1.1.1") == "keine Antwort"
