"""Simulierter UniFi-Controller (UniFi-OS-Konsole) für die Gesamtprobe.

Spricht
- die **alte API**: ``POST /api/auth/login`` (Cookie ``TOKEN`` + ``x-csrf-token``),
  ``/proxy/network/api/s/<site>/stat/device|stat/sta|stat/health|stat/event`` und
  ``list/alarm`` im Format von ``stat/device`` (port_table mit ``rx_bytes-r``,
  ``tx_bytes-r``, ``speed``, ``up``, ``is_uplink``; radio_table_stats mit ``cu_total``),
- die **Integration API** unter ``/proxy/network/integration/v1`` mit ``X-API-KEY``
  (Rückfall, wenn die alte API ausfällt).

Netz (Namen mit Etage, damit die Etagen-Automatik greift)::

    UDM Pro (Gateway)
      └─ Port 1: Switch EG
            ├─ Port 2: AP EG
            ├─ Port 3: Switch 1.OG ── Port 5: AP 1.OG
            │                     └── Port 6: NAS-1OG (kabel)
            └─ Port 4: PC-Wohnzimmer (Agent, Kabel)

Steuerung (nur für Tests):
- ``POST /_fake/scenario`` mit ``{"name": "normal" | "stoerung"}`` oder
  ``{"faults": ["crc", "speed_drop", "uplink_saturated", "ap_congestion", "roam",
  "new_device", "controller_log"], "legacy_down": false}``
- ``GET /_fake/state`` – aktive Störungen und Zähler der Abrufe je Pfad.

Kein HTTPS: Der Client (``nc/unifi/client.py``) nimmt die URL so, wie sie
eingetragen ist; ``http://`` genügt, ``verify_ssl`` spielt dann keine Rolle.
"""
from __future__ import annotations

import argparse
import copy
import secrets
import threading
import time
from collections import Counter
from typing import Optional

from ._http import BackgroundHTTPServer, Request, Response, json_response

USERNAME = "nc-readonly"
PASSWORD = "Nur-Lesen-123"
API_KEY = "fake-integration-key"
SITE = "default"

GW = "aa:bb:cc:00:00:01"
SW_EG = "aa:bb:cc:00:00:02"
SW_OG = "aa:bb:cc:00:00:03"
AP_EG = "aa:bb:cc:dd:ee:01"
AP_OG = "aa:bb:cc:dd:ee:02"

ALL_FAULTS = ("crc", "speed_drop", "uplink_saturated", "ap_congestion", "roam", "new_device", "controller_log")

# MACs der Agenten (die Agenten-Hülle run_agent.py setzt sie fest)
AGENT1_MAC = "02:00:00:00:00:a1"   # PC-Buero, WLAN an AP 1.OG
AGENT2_MAC = "02:00:00:00:00:a2"   # PC-Wohnzimmer, Kabel an Switch EG Port 4
PHONE_MAC = "02:00:00:00:00:b1"
NAS_MAC = "02:00:00:00:00:c1"
TV_MAC = "02:00:00:00:00:c2"
TABLET_MAC = "02:00:00:00:00:d1"

MBIT = 1_000_000 / 8   # Byte/s je Mbit/s


class FakeController:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.faults: set[str] = set()
        self.legacy_down = False
        self.tokens: set[str] = set()
        self.requests: Counter = Counter()
        self.crc_errors = 0
        self.started = time.time()

    # ------------------------------------------------------------ Steuerung

    def set_scenario(self, data: dict) -> dict:
        with self.lock:
            name = data.get("name")
            if name == "normal":
                self.faults = set()
                self.legacy_down = False
            elif name == "stoerung":
                self.faults = set(ALL_FAULTS)
            if "faults" in data:
                unknown = set(data["faults"]) - set(ALL_FAULTS)
                if unknown:
                    raise ValueError(f"Unbekannte Störung: {sorted(unknown)}")
                self.faults = set(data["faults"])
            if "legacy_down" in data:
                self.legacy_down = bool(data["legacy_down"])
                if self.legacy_down:
                    self.tokens.clear()   # laufende Sitzungen ungültig
            return self.state()

    def state(self) -> dict:
        return {"faults": sorted(self.faults), "legacy_down": self.legacy_down,
                "requests": dict(self.requests), "uptime": time.time() - self.started}

    # ------------------------------------------------------------ Daten

    def devices(self) -> list[dict]:
        f = self.faults
        uptime = int(time.time() - self.started) + 86_400
        og_link = 100 if "speed_drop" in f else 1000
        og_up_rx = (95.5 if "uplink_saturated" in f else 40.0) * MBIT
        if "crc" in f:
            self.crc_errors += 40      # je Abruf neue Fehler -> Zuwachs je Abfrage
        ap_cu = 92 if "ap_congestion" in f else 24
        return [
            {"_id": "d-gw", "mac": GW, "name": "UDM Pro", "model": "UDMPRO", "type": "udm", "state": 1,
             "ip": "192.168.1.1", "version": "4.0.6", "uptime": uptime,
             "system-stats": {"cpu": "18.5", "mem": "47.0"}, "general_temperature": 52,
             "uplink": {"rx_bytes-r": 40 * MBIT, "tx_bytes-r": 6 * MBIT, "speed": 1000, "name": "eth8"},
             "port_table": [
                 {"port_idx": 9, "name": "WAN", "network_name": "wan", "up": True, "speed": 1000,
                  "is_uplink": True, "rx_bytes-r": 40 * MBIT, "tx_bytes-r": 6 * MBIT},
                 {"port_idx": 1, "name": "Switch EG", "up": True, "speed": 1000,
                  "rx_bytes-r": 6 * MBIT, "tx_bytes-r": 40 * MBIT, "rx_errors": 0, "tx_errors": 0}],
             "num_sta": 5},
            {"_id": "d-sw-eg", "mac": SW_EG, "name": "Switch EG", "model": "USL16LP", "type": "usw", "state": 1,
             "ip": "192.168.1.2", "version": "7.1.26", "uptime": uptime,
             "uplink": {"uplink_mac": GW, "uplink_remote_port": 1, "rx_bytes-r": 40 * MBIT,
                        "tx_bytes-r": 6 * MBIT, "speed": 1000},
             "port_table": [
                 {"port_idx": 1, "name": "Uplink UDM", "up": True, "speed": 1000, "is_uplink": True,
                  "rx_bytes-r": 40 * MBIT, "tx_bytes-r": 6 * MBIT, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 2, "name": "AP EG", "up": True, "speed": 1000,
                  "rx_bytes-r": 1 * MBIT, "tx_bytes-r": 8 * MBIT, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 3, "name": "Switch 1.OG", "up": True, "speed": og_link,
                  "rx_bytes-r": 4 * MBIT, "tx_bytes-r": og_up_rx, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 4, "name": "PC-Wohnzimmer", "up": True, "speed": 1000,
                  "rx_bytes-r": 0.5 * MBIT, "tx_bytes-r": 3 * MBIT, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 5, "name": "Port 5", "up": False, "speed": 0}]},
            {"_id": "d-sw-og", "mac": SW_OG, "name": "Switch 1.OG", "model": "USMINI", "type": "usw", "state": 1,
             "ip": "192.168.1.3", "version": "2.1.6", "uptime": uptime,
             "uplink": {"uplink_mac": SW_EG, "uplink_remote_port": 3, "rx_bytes-r": og_up_rx,
                        "tx_bytes-r": 4 * MBIT, "speed": og_link},
             "port_table": [
                 {"port_idx": 1, "name": "Uplink", "up": True, "speed": og_link, "is_uplink": True,
                  "rx_bytes-r": og_up_rx, "tx_bytes-r": 4 * MBIT, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 5, "name": "AP 1.OG", "up": True, "speed": 1000,
                  "rx_bytes-r": 2 * MBIT, "tx_bytes-r": og_up_rx * 0.7, "rx_errors": 0, "tx_errors": 0},
                 {"port_idx": 6, "name": "NAS-1OG", "up": True, "speed": 1000,
                  "rx_bytes-r": 1 * MBIT, "tx_bytes-r": og_up_rx * 0.25,
                  "rx_errors": self.crc_errors, "tx_errors": 0, "rx_dropped": self.crc_errors // 4}]},
            {"_id": "d-ap-eg", "mac": AP_EG, "name": "AP EG", "model": "U6LR", "type": "uap", "state": 1,
             "ip": "192.168.1.10", "version": "6.6.77", "uptime": uptime,
             "uplink": {"uplink_mac": SW_EG, "uplink_remote_port": 2, "rx_bytes-r": 8 * MBIT,
                        "tx_bytes-r": 1 * MBIT, "speed": 1000},
             "radio_table_stats": [{"name": "wifi0", "radio": "ng", "channel": 6, "satisfaction": 96, "cu_total": 31},
                                   {"name": "wifi1", "radio": "na", "channel": 36, "satisfaction": 98, "cu_total": 12}],
             "vap_table": [{"essid": "Zuhause", "radio": "ng", "num_sta": 2, "bssid": "aa:bb:cc:dd:e1:10"},
                           {"essid": "Zuhause", "radio": "na", "num_sta": 1, "bssid": "aa:bb:cc:dd:e1:20"}],
             "num_sta": 3},
            {"_id": "d-ap-og", "mac": AP_OG, "name": "AP 1.OG", "model": "U6Pro", "type": "uap", "state": 1,
             "ip": "192.168.1.11", "version": "6.6.77", "uptime": uptime,
             "uplink": {"uplink_mac": SW_OG, "uplink_remote_port": 5, "rx_bytes-r": og_up_rx * 0.7,
                        "tx_bytes-r": 2 * MBIT, "speed": 1000},
             "radio_table_stats": [{"name": "wifi0", "radio": "ng", "channel": 11, "satisfaction": 90, "cu_total": 35},
                                   {"name": "wifi1", "radio": "na", "channel": 44, "satisfaction": 88,
                                    "cu_total": ap_cu}],
             "vap_table": [{"essid": "Zuhause", "radio": "na", "num_sta": 2, "bssid": "aa:bb:cc:dd:e2:20"}],
             "num_sta": 2},
        ]

    def clients(self) -> list[dict]:
        f = self.faults
        phone_ap = AP_OG if "roam" in f else AP_EG
        out = [
            {"mac": AGENT1_MAC, "hostname": "pc-buero", "name": "PC-Buero", "ip": "192.168.1.51",
             "is_wired": False, "ap_mac": AP_OG, "signal": -67, "rssi": 28, "channel": 44, "radio": "na",
             "bssid": "aa:bb:cc:dd:e2:20", "tx_rate": 400_000, "essid": "Zuhause"},
            {"mac": AGENT2_MAC, "hostname": "pc-wohnzimmer", "ip": "192.168.1.52", "is_wired": True,
             "sw_mac": SW_EG, "sw_port": 4},
            {"mac": PHONE_MAC, "hostname": "Handy-Marc", "ip": "192.168.1.60", "is_wired": False,
             "ap_mac": phone_ap, "signal": -58, "channel": 36 if phone_ap == AP_EG else 44, "radio": "na",
             "bssid": "aa:bb:cc:dd:e1:20" if phone_ap == AP_EG else "aa:bb:cc:dd:e2:20", "tx_rate": 866_000},
            {"mac": NAS_MAC, "hostname": "NAS-1OG", "ip": "192.168.1.5", "is_wired": True,
             "sw_mac": SW_OG, "sw_port": 6},
            {"mac": TV_MAC, "hostname": "TV-Wohnzimmer", "ip": "192.168.1.70", "is_wired": False,
             "ap_mac": AP_EG, "signal": -71, "channel": 6, "radio": "ng", "bssid": "aa:bb:cc:dd:e1:10",
             "tx_rate": 72_000},
        ]
        if "new_device" in f:
            out.append({"mac": TABLET_MAC, "hostname": "Unbekanntes-Tablet", "ip": "192.168.1.99",
                        "is_wired": False, "ap_mac": AP_OG, "signal": -63, "channel": 44, "radio": "na",
                        "bssid": "aa:bb:cc:dd:e2:20", "tx_rate": 300_000})
        return out

    def health(self) -> list[dict]:
        return [{"subsystem": "www", "status": "ok", "latency": 11, "xput_down": 940.0, "xput_up": 48.0},
                {"subsystem": "wan", "status": "ok", "wan_ip": "203.0.113.7"},
                {"subsystem": "lan", "status": "ok", "num_sw": 2},
                {"subsystem": "wlan", "status": "ok", "num_ap": 2}]

    def events(self) -> list[dict]:
        if "controller_log" not in self.faults:
            return [{"_id": "ev-boot", "key": "EVT_AP_Connected", "msg": "AP[AP EG] was connected",
                     "time": int(self.started * 1000), "ap_name": "AP EG"}]
        now_ms = int(time.time() * 1000)
        return [{"_id": "ev-radar", "key": "EVT_AP_RadarDetected",
                 "msg": "AP[AP 1.OG] radar detected on channel 52, DFS channel change to 44",
                 "time": now_ms - 5000, "ap_name": "AP 1.OG"},
                {"_id": "ev-sw-lost", "key": "EVT_SW_Lost_Contact",
                 "msg": "Switch[Switch 1.OG] lost contact for 12 seconds", "time": now_ms - 3000,
                 "sw_name": "Switch 1.OG"}]

    def alarms(self) -> list[dict]:
        if "controller_log" not in self.faults:
            return []
        return [{"_id": "al-stp", "key": "EVT_SW_StpPortBlocking",
                 "msg": "Switch[Switch 1.OG] STP port blocking on port 6", "time": int(time.time() * 1000),
                 "sw_name": "Switch 1.OG", "archived": False}]

    # ------------------------------------------------------------ Integration API

    def int_devices(self) -> list[dict]:
        feats = {"udm": ["gateway", "switching"], "usw": ["switching"], "uap": ["accessPoint"]}
        return [{"id": d["_id"], "name": d["name"], "model": d["model"], "macAddress": d["mac"].upper(),
                 "ipAddress": d["ip"], "state": "ONLINE", "firmwareVersion": d["version"],
                 "features": feats[d["type"]]} for d in self.devices()]

    def int_detail(self, dev_id: str) -> Optional[dict]:
        by_id = {d["_id"]: d for d in self.devices()}
        d = by_id.get(dev_id)
        if d is None:
            return None
        mac_to_id = {x["mac"]: x["_id"] for x in by_id.values()}
        out = next(x for x in self.int_devices() if x["id"] == dev_id)
        up = d.get("uplink") or {}
        if up.get("uplink_mac"):
            out["uplink"] = {"deviceId": mac_to_id.get(up["uplink_mac"]), "portIdx": up.get("uplink_remote_port"),
                             "speedMbps": up.get("speed")}
        if d.get("port_table"):
            out["interfaces"] = {"ports": [{"idx": p["port_idx"], "name": p.get("name"),
                                            "state": "UP" if p.get("up") else "DOWN",
                                            "speedMbps": p.get("speed") or 0} for p in d["port_table"]]}
        return out

    def int_stats(self, dev_id: str) -> Optional[dict]:
        d = next((x for x in self.devices() if x["_id"] == dev_id), None)
        if d is None:
            return None
        up = d.get("uplink") or {}
        ss = d.get("system-stats") or {}
        return {"uptimeSec": d.get("uptime"),
                "cpuUtilizationPct": float(ss.get("cpu") or 4.0), "memoryUtilizationPct": float(ss.get("mem") or 30.0),
                "uplink": {"rxRateBps": (up.get("rx_bytes-r") or 0) * 8, "txRateBps": (up.get("tx_bytes-r") or 0) * 8}}

    def int_clients(self) -> list[dict]:
        mac_to_id = {d["mac"]: d["_id"] for d in self.devices()}
        out = []
        for c in self.clients():
            parent = c.get("ap_mac") or c.get("sw_mac")
            out.append({"id": "c-" + c["mac"][-2:], "name": c.get("name") or c.get("hostname"),
                        "type": "WIRED" if c.get("is_wired") else "WIRELESS", "macAddress": c["mac"],
                        "ipAddress": c.get("ip"), "uplinkDeviceId": mac_to_id.get(parent)})
        return out

    # ------------------------------------------------------------ HTTP

    def handle(self, req: Request) -> Response:
        path = req.path
        with self.lock:
            self.requests[path] += 1
        if path == "/_fake/scenario" and req.method == "POST":
            try:
                return json_response(200, self.set_scenario(req.json() or {}))
            except ValueError as e:
                return json_response(400, {"error": str(e)})
        if path == "/_fake/state":
            with self.lock:
                return json_response(200, self.state())

        if path == "/api/auth/login" and req.method == "POST":
            data = req.json() or {}
            if self.legacy_down or data.get("username") != USERNAME or data.get("password") != PASSWORD:
                return json_response(401, {"error": "Invalid username or password"})
            token = secrets.token_hex(8)
            with self.lock:
                self.tokens.add(token)
            return json_response(200, {"username": USERNAME},
                                 headers={"Set-Cookie": f"TOKEN={token}; Path=/; HttpOnly",
                                          "X-CSRF-Token": "csrf-" + token})
        if path == "/api/login":      # klassischer Controller: gibt es hier nicht
            return json_response(404, {})

        legacy_prefix = f"/proxy/network/api/s/{SITE}/"
        if path.startswith(legacy_prefix):
            cookie = req.headers.get("cookie", "")
            token = next((p.split("=", 1)[1] for p in cookie.split("; ") if p.startswith("TOKEN=")), None)
            if self.legacy_down or token not in self.tokens:
                return json_response(401, {"meta": {"rc": "error", "msg": "api.err.LoginRequired"}, "data": []})
            rest = path[len(legacy_prefix):]
            with self.lock:
                routes = {"stat/device": self.devices, "stat/sta": self.clients, "stat/health": self.health,
                          "stat/event": self.events, "list/alarm": self.alarms}
                fn = routes.get(rest)
                data = copy.deepcopy(fn()) if fn else None
            if data is None:
                return json_response(404, {"meta": {"rc": "error", "msg": "api.err.NotFound"}, "data": []})
            return json_response(200, {"meta": {"rc": "ok"}, "data": data})

        int_prefix = "/proxy/network/integration/v1"
        if path.startswith(int_prefix):
            if req.headers.get("x-api-key") != API_KEY:
                return json_response(401, {"statusCode": 401, "statusName": "UNAUTHORIZED"})
            rest = path[len(int_prefix):]
            offset, limit = int(req.query.get("offset", 0)), int(req.query.get("limit", 200))

            def page(items: list[dict]) -> Response:
                chunk = items[offset:offset + limit]
                return json_response(200, {"offset": offset, "limit": limit, "count": len(chunk),
                                           "totalCount": len(items), "data": chunk})
            with self.lock:
                if rest == "/sites":
                    return page([{"id": "site-1", "internalReference": SITE, "name": "Default"}])
                if rest == "/sites/site-1/devices":
                    return page(self.int_devices())
                if rest == "/sites/site-1/clients":
                    return page(self.int_clients())
                if rest.startswith("/sites/site-1/devices/"):
                    tail = rest[len("/sites/site-1/devices/"):].split("/")
                    if len(tail) == 1:
                        d = self.int_detail(tail[0])
                    elif tail[1:] == ["statistics", "latest"]:
                        d = self.int_stats(tail[0])
                    else:
                        d = None
                    return json_response(200, d) if d is not None else json_response(404, {})
            return json_response(404, {})
        return json_response(404, {"error": "unbekannt", "path": path})


def start(port: int = 0) -> tuple[FakeController, BackgroundHTTPServer]:
    ctrl = FakeController()
    srv = BackgroundHTTPServer(ctrl.handle, port=port).start()
    return ctrl, srv


if __name__ == "__main__":   # python -m tests.e2e.fakes.unifi_controller --port 8443
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8443)
    args = ap.parse_args()
    _, server = start(args.port)
    print(f"Simulierter UniFi-Controller auf {server.url} (Nutzer {USERNAME}, API-Key {API_KEY})")
    threading.Event().wait()
