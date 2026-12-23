"""Simulierter UniFi-Controller (alte API und Integration API) für die P2-Tests."""
from __future__ import annotations

import json

import httpx

SW_EG = "aa:bb:cc:00:00:02"
AP_OG = "aa:bb:cc:dd:ee:01"
GW = "aa:bb:cc:00:00:01"


def legacy_devices(sw_uplink_rx=15_625_000, sw_port3_tx=1_000_000, ap_state=1):
    """Gateway, Switch EG (Uplink zum Gateway), AP 1.OG (an Switch Port 5)."""
    return [
        {"mac": GW, "name": "UDM Pro", "type": "udm", "state": 1, "uptime": 100000,
         "system-stats": {"cpu": "12", "mem": "40"}, "general_temperature": 50,
         "uplink": {"rx_bytes-r": 50_000_000, "tx_bytes-r": 5_000_000, "speed": 1000},
         "port_table": [
             {"port_idx": 9, "name": "WAN", "network_name": "wan", "up": True, "speed": 1000,
              "rx_bytes-r": 50_000_000, "tx_bytes-r": 5_000_000, "is_uplink": True},
             {"port_idx": 1, "name": "LAN 1", "up": True, "speed": 1000,
              "rx_bytes-r": 2_000_000, "tx_bytes-r": 15_625_000}]},
        {"mac": SW_EG, "name": "Switch EG", "type": "usw", "state": 1,
         "uplink": {"uplink_mac": GW, "uplink_remote_port": 1, "rx_bytes-r": sw_uplink_rx,
                    "tx_bytes-r": 2_250_000, "speed": 1000},
         "port_table": [
             {"port_idx": 1, "name": "Uplink", "up": True, "speed": 1000, "is_uplink": True,
              "rx_bytes-r": sw_uplink_rx, "tx_bytes-r": 2_250_000},
             {"port_idx": 3, "name": "NAS", "up": True, "speed": 1000,
              "rx_bytes-r": 10_000, "tx_bytes-r": sw_port3_tx},
             {"port_idx": 4, "name": "Port 4", "up": False, "speed": 0},
             {"port_idx": 5, "name": "AP 1.OG", "up": True, "speed": 1000,
              "rx_bytes-r": 500_000, "tx_bytes-r": 3_875_000}]},
        {"mac": AP_OG, "name": "AP 1.OG", "type": "uap", "state": ap_state,
         "uplink": {"uplink_mac": SW_EG, "uplink_remote_port": 5, "rx_bytes-r": 3_875_000,
                    "tx_bytes-r": 500_000, "speed": 1000},
         "radio_table_stats": [{"name": "ng", "satisfaction": 95, "cu_total": 20}]},
    ]


def legacy_clients():
    return [
        {"mac": "11:22:33:44:55:66", "hostname": "Notebook-Marc", "ip": "192.168.1.20", "is_wired": False,
         "ap_mac": AP_OG, "signal": -61, "rssi": 34, "channel": 6, "radio": "ng",
         "bssid": "aa:bb:cc:dd:ee:10", "tx_rate": 144000},
        {"mac": "66:55:44:33:22:11", "name": "NAS", "ip": "192.168.1.5", "is_wired": True,
         "sw_mac": SW_EG, "sw_port": 3},
    ]


def legacy_transport(devices=None, clients=None, login_status=200):
    devices = devices if devices is not None else legacy_devices()
    clients = clients if clients is not None else legacy_clients()

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/api/auth/login":
            return httpx.Response(login_status, headers={"x-csrf-token": "t"}, json={})
        routes = {
            "/proxy/network/api/s/default/stat/device": devices,
            "/proxy/network/api/s/default/stat/sta": clients,
            "/proxy/network/api/s/default/stat/health": [{"subsystem": "www", "latency": 9, "status": "ok"},
                                                        {"subsystem": "wan", "status": "ok"}],
            "/proxy/network/api/s/default/stat/event": [],
            "/proxy/network/api/s/default/list/alarm": [],
        }
        if path in routes:
            return httpx.Response(200, json={"meta": {"rc": "ok"}, "data": routes[path]})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def legacy_client(**kw):
    from nc.unifi.client import UnifiClient
    c = UnifiClient("https://udm.local", "ro", "pw")
    c._client = httpx.AsyncClient(transport=legacy_transport(**kw))
    return c


# --------------------------------------------------------------------------- Integration API

INT_DEVICES = [
    {"id": "d-gw", "name": "UDM Pro", "model": "UDM-Pro", "macAddress": "AA:BB:CC:00:00:01",
     "ipAddress": "192.168.1.1", "state": "ONLINE", "features": ["switching", "gateway"]},
    {"id": "d-sw", "name": "Switch EG", "model": "USW-Lite-16-PoE", "macAddress": "AA:BB:CC:00:00:02",
     "ipAddress": "192.168.1.2", "state": "ONLINE", "features": ["switching"]},
    {"id": "d-ap", "name": "AP 1.OG", "model": "U6-Pro", "macAddress": "aa:bb:cc:dd:ee:01",
     "ipAddress": "192.168.1.3", "state": "OFFLINE", "features": ["accessPoint"]},
]
INT_DETAIL = {
    "d-sw": {"uplink": {"deviceId": "d-gw"},
             "interfaces": {"ports": [{"idx": 1, "state": "UP", "speedMbps": 1000},
                                      {"idx": 2, "state": "DOWN", "speedMbps": 0}]}},
    "d-ap": {"uplink": {"deviceId": "d-sw"}},
}
INT_STATS = {
    "d-gw": {"uptimeSec": 5000, "cpuUtilizationPct": 95.0, "memoryUtilizationPct": 50.0,
             "uplink": {"txRateBps": 4_000_000, "rxRateBps": 80_000_000}},
    "d-sw": {"uptimeSec": 9000, "cpuUtilizationPct": 3.0, "memoryUtilizationPct": 30.0,
             "uplink": {"txRateBps": 18_000_000, "rxRateBps": 125_000_000}},
}
INT_CLIENTS = [
    {"id": "c1", "name": "TV-Box", "type": "WIRELESS", "macAddress": "de:ad:be:ef:00:01",
     "ipAddress": "192.168.1.40", "uplinkDeviceId": "d-ap"},
    {"id": "c2", "name": "Drucker", "type": "WIRED", "macAddress": "de:ad:be:ef:00:02",
     "ipAddress": "192.168.1.41", "uplinkDeviceId": "d-sw"},
]


def integration_transport(prefix="/proxy/network/integration/v1", key="KEY", stats_latest=True, calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        if req.headers.get("x-api-key") != key:
            return httpx.Response(401, json={})
        path = req.url.path
        if not path.startswith(prefix):
            return httpx.Response(404, json={})
        rest = path[len(prefix):]
        offset = int(req.url.params.get("offset", 0))
        limit = int(req.url.params.get("limit", 200))

        def page(items):
            return httpx.Response(200, json={"offset": offset, "limit": limit, "count": len(items[offset:offset + limit]),
                                             "totalCount": len(items), "data": items[offset:offset + limit]})
        if rest == "/sites":
            return page([{"id": "s-other", "internalReference": "other", "name": "Andere"},
                         {"id": "s-1", "internalReference": "default", "name": "Default"}])
        if rest == "/sites/s-1/devices":
            return page(INT_DEVICES)
        if rest == "/sites/s-1/clients":
            return page(INT_CLIENTS)
        for dev_id in ("d-gw", "d-sw", "d-ap"):
            base = f"/sites/s-1/devices/{dev_id}"
            if rest == base:
                return httpx.Response(200, json={**next(d for d in INT_DEVICES if d["id"] == dev_id),
                                                 **INT_DETAIL.get(dev_id, {})})
            if rest == base + ("/statistics/latest" if stats_latest else "/statistics"):
                if dev_id in INT_STATS:
                    return httpx.Response(200, json=INT_STATS[dev_id])
                return httpx.Response(200, json={"uptimeSec": 10})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def integration_client(**kw):
    from nc.unifi.integration import IntegrationClient
    key = kw.pop("client_key", "KEY")
    return IntegrationClient("https://udm.local", key, transport=integration_transport(**kw))


def dumps(x) -> str:
    return json.dumps(x)
