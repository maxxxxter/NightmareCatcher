"""Simulierter Speed-Monitor (udm-wan-speed-monitor).

- ``GET /metrics``: Prometheus-Textformat mit den Metriken, die
  ``nc/bridge/prometheus.py`` liest (``udm_wan_*`` je WAN mit Label ``wan``,
  ``udm_internet_*``), zwei Leitungen, WAN1 aktiv.
- ``POST /_fake/wan`` ``{"up": false, "download_mbps": 120}`` ändert die Werte.
- ``send_webhook(...)`` schickt eine Meldung wie der echte Speed-Monitor an
  ``POST /api/v2/bridge/webhook`` (Token im Header ``X-NC-Token``).
"""
from __future__ import annotations

import argparse
import threading
from typing import Optional

import httpx

from ._http import BackgroundHTTPServer, Request, Response, json_response, text_response


class FakeSpeedMonitor:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.wan1_up = True
        self.download_mbps = 940.0
        self.upload_mbps = 48.5
        self.latency_ms = 9.8
        self.rtt_ms = 12.4
        self.jitter_ms = 1.7
        self.loss_percent = 0.0
        self.scrapes = 0

    def metrics(self) -> str:
        up = 1 if self.wan1_up else 0
        down = self.download_mbps * 1e6 if self.wan1_up else 0
        lines = [
            "# HELP udm_wan_download_bps Aktueller Download je WAN in Bit/s",
            "# TYPE udm_wan_download_bps gauge",
            f'udm_wan_download_bps{{wan="WAN1"}} {down:.0f}',
            'udm_wan_download_bps{wan="WAN2"} 0',
            "# TYPE udm_wan_upload_bps gauge",
            f'udm_wan_upload_bps{{wan="WAN1"}} {self.upload_mbps * 1e6 if self.wan1_up else 0:.0f}',
            'udm_wan_upload_bps{wan="WAN2"} 0',
            "# TYPE udm_wan_latency_ms gauge",
            f'udm_wan_latency_ms{{wan="WAN1"}} {self.latency_ms}',
            'udm_wan_latency_ms{wan="WAN2"} 31.0',
            "# TYPE udm_wan_up gauge",
            f'udm_wan_up{{wan="WAN1"}} {up}',
            'udm_wan_up{wan="WAN2"} 1',
            "# TYPE udm_wan_active gauge",
            f'udm_wan_active{{wan="WAN1"}} {up}',
            f'udm_wan_active{{wan="WAN2"}} {1 - up}',
            'udm_wan_period_bytes{wan="WAN1",period="day"} 81234567890',
            "# TYPE udm_internet_rtt_ms gauge",
            f"udm_internet_rtt_ms {self.rtt_ms}",
            f"udm_internet_jitter_ms {self.jitter_ms}",
            f"udm_internet_loss_percent {self.loss_percent}",
            "# eine fremde Metrik, die ignoriert werden muss",
            'process_cpu_seconds_total 12.5',
        ]
        return "\n".join(lines) + "\n"

    def handle(self, req: Request) -> Response:
        if req.path == "/metrics":
            with self.lock:
                self.scrapes += 1
                return text_response(200, self.metrics(), "text/plain; version=0.0.4; charset=utf-8")
        if req.path == "/_fake/wan" and req.method == "POST":
            data = req.json() or {}
            with self.lock:
                if "up" in data:
                    self.wan1_up = bool(data["up"])
                for key in ("download_mbps", "upload_mbps", "latency_ms", "rtt_ms", "jitter_ms", "loss_percent"):
                    if key in data:
                        setattr(self, key, float(data[key]))
            return json_response(200, {"ok": True})
        if req.path == "/_fake/state":
            return json_response(200, {"scrapes": self.scrapes, "wan1_up": self.wan1_up})
        return json_response(404, {})


def send_webhook(nc_url: str, token: str, *, title: str, message: str, level: str = "warning",
                 wan: str = "WAN1", content: Optional[dict] = None, via: str = "header") -> httpx.Response:
    """Meldung wie vom Speed-Monitor. via = header | bearer | query."""
    body = {"title": title, "message": message, "wan": wan, "level": level, "content": content or {},
            "source": "udm-wan-speed-monitor", "extra_feld": "darf mitkommen"}
    url = f"{nc_url}/api/v2/bridge/webhook"
    headers = {}
    if via == "header":
        headers["X-NC-Token"] = token
    elif via == "bearer":
        headers["Authorization"] = f"Bearer {token}"
    else:
        url += f"?token={token}"
    return httpx.post(url, json=body, headers=headers, timeout=10, trust_env=False)


def start(port: int = 0) -> tuple[FakeSpeedMonitor, BackgroundHTTPServer]:
    mon = FakeSpeedMonitor()
    return mon, BackgroundHTTPServer(mon.handle, port=port).start()


if __name__ == "__main__":   # python -m tests.e2e.fakes.speed_monitor --port 9877
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9877)
    args = ap.parse_args()
    _, server = start(args.port)
    print(f"Simulierter Speed-Monitor: {server.url}/metrics")
    threading.Event().wait()
