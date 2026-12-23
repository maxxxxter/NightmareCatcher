import asyncio

import httpx
import pytest
from nc.bridge import prometheus as p

SAMPLE = """\
# HELP udm_wan_download_bps Download
# TYPE udm_wan_download_bps gauge
udm_wan_download_bps{wan="WAN1"} 9.5e+08
udm_wan_download_bps{wan="WAN2"} 5.0e+07
udm_wan_upload_bps{wan="WAN1"} 4.8e+07
udm_wan_upload_bps{wan="WAN2"} 1.0e+07
udm_wan_latency_ms{wan="WAN1"} 12.5
udm_wan_latency_ms{wan="WAN2"} 30
udm_wan_up{wan="WAN1"} 1
udm_wan_up{wan="WAN2"} 1
udm_wan_active{wan="WAN1"} 0
udm_wan_active{wan="WAN2"} 1
udm_wan_period_bytes{wan="WAN1",period="month"} 123456
udm_internet_rtt_ms 14.2
udm_internet_jitter_ms 1.3
udm_internet_loss_percent 0
udm_other_metric 5
process_cpu_seconds_total 12
udm_wan_up{wan="WAN3"} NaN
"""


def test_parse_skips_comments_unknown_and_nan():
    s = p.parse_metrics(SAMPLE)
    names = {n for n, _, _ in s}
    assert "udm_other_metric" not in names and "process_cpu_seconds_total" not in names
    assert ("udm_wan_up", {"wan": "WAN3"}) not in [(n, lab) for n, lab, _ in s]
    assert ("udm_wan_download_bps", {"wan": "WAN1"}, 9.5e8) in s


def test_parse_label_escapes_and_timestamp():
    s = p.parse_metrics('udm_wan_up{wan="W\\"1",x="a,b"} 1 1700000000000\n')
    assert s == [("udm_wan_up", {"wan": 'W"1', "x": "a,b"}, 1.0)]


def test_select_prefers_active_wan_and_takes_unlabeled_internet_values():
    wan, vals = p.select_values(p.parse_metrics(SAMPLE))
    assert wan == "WAN2"
    ctx = p.to_context(vals)
    assert ctx == {"up": True, "latency_ms": 30.0, "down_bps": 5e7, "up_bps": 1e7,
                   "loss_percent": 0.0, "jitter_ms": 1.3}


def test_select_falls_back_to_up_wan_then_first():
    text = 'udm_wan_up{wan="A"} 0\nudm_wan_up{wan="B"} 1\nudm_wan_latency_ms{wan="B"} 9\n'
    assert p.select_values(p.parse_metrics(text))[0] == "B"
    text = 'udm_wan_up{wan="A"} 0\nudm_wan_up{wan="B"} 0\n'
    wan, vals = p.select_values(p.parse_metrics(text))
    assert wan == "A" and p.to_context(vals)["up"] is False


def test_single_wan_without_labels_and_rtt_fallback():
    text = "udm_wan_up 1\nudm_internet_rtt_ms 20\nudm_wan_download_bps 1000\n"
    wan, vals = p.select_values(p.parse_metrics(text))
    ctx = p.to_context(vals)
    assert wan is None and ctx["latency_ms"] == 20.0 and ctx["down_bps"] == 1000.0 and ctx["up"] is True


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_poll_once_writes_wan_context():
    from nc.db import repo_wan_context
    async def run():
        async with _client(lambda req: httpx.Response(200, text=SAMPLE)) as c:
            return await p.poll_once("http://sm:9877/metrics", c)
    assert asyncio.run(run()) is True
    row = repo_wan_context.latest("speed_monitor")
    assert row["down_bps"] == 5e7 and row["up"] is True and row["jitter_ms"] == 1.3
    st = p.status()
    assert st["wan"] == "WAN2" and st["last_error"] is None and st["consecutive_failures"] == 0


def test_poll_failures_emit_once_and_recovery_event():
    from nc.db import repo_events
    responses = iter([httpx.Response(500)] * 4 + [httpx.Response(200, text=SAMPLE)])

    async def run():
        async with _client(lambda req: next(responses)) as c:
            return [await p.poll_once("http://sm:9877/metrics", c) for _ in range(5)]
    assert asyncio.run(run()) == [False, False, False, False, True]
    msgs = [e["message"] for e in repo_events.since(0) if e["source"] == "bridge"]
    assert len(msgs) == 2
    assert "nicht erreichbar" in msgs[0] and "HTTP 500" in msgs[0]
    assert "wieder erreichbar" in msgs[1]


def test_fetch_errors_are_readable():
    async def run(handler, url="http://sm/metrics"):
        async with _client(handler) as c:
            return await p.read_once(url, c)

    with pytest.raises(p.BridgeError, match="Keine udm_"):
        asyncio.run(run(lambda r: httpx.Response(200, text="foo 1\n")))
    with pytest.raises(p.BridgeError, match="http://"):
        asyncio.run(run(lambda r: httpx.Response(200), url="ftp://x"))

    def boom(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(p.BridgeError, match="Nicht erreichbar"):
        asyncio.run(run(boom))
    with pytest.raises(p.BridgeError, match="zu groß"):
        asyncio.run(run(lambda r: httpx.Response(200, content=b"x" * (p.MAX_BYTES + 10))))


def test_event_detail_has_no_userinfo():
    from nc.db import repo_events
    assert p.safe_url("http://user:pw@sm:9877/metrics?token=x") == "http://***@sm:9877/metrics"
    assert p.safe_url("http://sm:9877/metrics") == "http://sm:9877/metrics"
    responses = iter([httpx.Response(500)] * 3 + [httpx.Response(200, text=SAMPLE)])

    async def run():
        async with _client(lambda req: next(responses)) as c:
            return [await p.poll_once("http://admin:geheim@sm:9877/metrics", c) for _ in range(4)]
    asyncio.run(run())
    evs = [e for e in repo_events.since(0) if e["source"] == "bridge"]
    assert len(evs) == 2
    for e in evs:
        assert "geheim" not in str(e) and "admin" not in str(e)
