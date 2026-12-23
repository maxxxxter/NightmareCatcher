"""P7: Endpunkte /api/v2/clients, /api/v2/clients/{mac}, /api/v2/topology."""
import time

GW, SW, AP = "aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02", "aa:bb:cc:dd:ee:01"
NB, TV = "11:22:33:44:55:66", "77:88:99:aa:bb:cc"


def _measure(name, ts, latency, target="Internet", loss_recv=10, rssi=None, bssid=None, conn="wlan", floor="1.OG"):
    from nc.db import repo_measurements
    repo_measurements.insert(ts, name, floor, target, "1.1.1.1", 10, loss_recv, (1 - loss_recv / 10) * 100,
                             latency, 1.0, conn, None, 36, rssi, "5", bssid, 433.0)


def _seed(now):
    from nc.db import repo_clients, repo_lan_throughput, repo_topology, repo_unifi
    repo_unifi.upsert_device(now, GW, "UDM Pro", "udm", 1, {"model": "UDMPRO"})
    repo_unifi.upsert_device(now, SW, "Switch EG", "usw", 1, {"model": "USW-Lite-8-PoE"})
    repo_unifi.upsert_device(now, AP, "AP 1.OG", "uap", 1, {"model": "U6-Pro", "satisfaction": 95, "num_sta": 2})
    repo_unifi.set_floor(SW, "EG")
    repo_unifi.set_floor(AP, "1.OG")
    repo_topology.upsert(SW, GW, 2, ts=now)
    repo_topology.upsert(AP, SW, 5, ts=now)
    repo_lan_throughput.insert([
        {"device_mac": SW, "port_idx": None, "rx_bps": 800e6, "tx_bps": 20e6, "link_mbps": 1000},
        {"device_mac": AP, "port_idx": None, "rx_bps": 4e6, "tx_bps": 31e6, "link_mbps": None},
    ], ts=now)
    repo_clients.upsert(NB, now - 60, name="Notebook", is_wired=False, ap_mac=AP)
    repo_clients.insert_sample(NB, "agent", ts=now - 3000, rssi=-60, band="5", bssid=AP)
    repo_clients.insert_sample(NB, "agent", ts=now - 2000, rssi=-62, band="5", bssid="aa:bb:cc:dd:ee:99")
    repo_clients.insert_sample(NB, "agent", ts=now - 30, rssi=-74, band="5", bssid=AP)
    repo_clients.upsert(TV, now - 30, name="TV-Box", is_wired=True, switch_mac=SW, switch_port=3)
    repo_clients.set_known(TV)
    for i in range(20):
        _measure("Notebook", now - 1200 + i * 60, 10 + i)
        _measure("Notebook", now - 1200 + i * 60, 2.0, target="Gateway")
    _measure("PC-Alt", now - 10, 8.0, conn="lan", floor="EG")


def test_clients_list(clients):
    remote, _ = clients
    now = time.time()
    _seed(now)
    r = remote.get("/api/v2/clients")
    assert r.status_code == 200
    items = {c["mac"]: c for c in r.json()["items"]}
    nb = items[NB]
    assert nb["is_agent"] and nb["ap_name"] == "AP 1.OG" and nb["floor"] == "1.OG"
    assert nb["rssi"] == -74 and nb["band"] == "5"
    assert nb["level"] == "warning"           # -74 dBm < -70 (Warnschwelle)
    assert 25 <= nb["latency_p95_ms"] <= 29   # p95 über 10..29 ms zum Ziel Internet
    tv = items[TV]
    assert tv["switch_name"] == "Switch EG" and tv["switch_port"] == 3 and tv["is_known"]
    assert tv["floor"] == "EG" and tv["rssi"] is None and not tv["is_agent"] and tv["level"] == "ok"
    alt = items["agent:PC-Alt"]               # Agent ohne MAC
    assert alt["is_agent"] and alt["is_wired"] and alt["level"] == "ok"


def test_client_detail(clients):
    remote, _ = clients
    now = time.time()
    _seed(now)
    r = remote.get(f"/api/v2/clients/{NB.upper()}?range=1h")
    assert r.status_code == 200
    d = r.json()
    assert d["client"]["mac"] == NB and d["range"] == "1h"
    assert [s["rssi"] for s in d["samples"]] == [-60, -62, -74]
    assert [x["to_ap"] for x in d["roams"]] == ["aa:bb:cc:dd:ee:99", "AP 1.OG"]
    assert d["roams"][0]["from_ap"] == "AP 1.OG"
    lat = d["latency"]
    assert [x["target"] for x in lat] == ["Internet", "Gateway"]
    assert lat[0]["count"] == 20 and lat[0]["p50_ms"] == 19.5 and lat[0]["max_ms"] == 29.0
    assert sum(b["count"] for b in lat[0]["histogram"]) == 20
    assert lat[1]["p95_ms"] == 2.0


def test_client_detail_agent_id_and_errors(clients):
    remote, _ = clients
    now = time.time()
    _seed(now)
    r = remote.get("/api/v2/clients/agent:PC-Alt")
    assert r.status_code == 200 and r.json()["client"]["name"] == "PC-Alt"
    assert remote.get("/api/v2/clients/00:00:00:00:00:00").status_code == 404
    assert remote.get(f"/api/v2/clients/{NB}?range=2w").status_code == 422


def test_topology(clients):
    remote, _ = clients
    now = time.time()
    _seed(now)
    r = remote.get("/api/v2/topology")
    assert r.status_code == 200
    nodes = {n["id"]: n for n in r.json()["nodes"]}
    assert nodes[GW]["type"] == "gateway" and nodes[GW]["parent"] is None
    assert nodes[SW]["parent"] == GW and nodes[SW]["port"] == 2
    assert nodes[SW]["utilization_pct"] == 80.0 and nodes[SW]["level"] == "warning"
    assert nodes[AP]["parent"] == SW and nodes[AP]["utilization_pct"] is None and nodes[AP]["level"] == "ok"
    assert nodes[NB]["type"] == "agent" and nodes[NB]["parent"] == AP
    assert nodes[TV]["type"] == "client" and nodes[TV]["parent"] == SW and nodes[TV]["port"] == 3
    assert nodes["agent:PC-Alt"]["parent"] is None


def test_topology_guesses_gateway_parent_and_offline(clients):
    from nc.db import repo_unifi
    remote, _ = clients
    now = time.time()
    repo_unifi.upsert_device(now, GW, "UDM", "udm", 1, {})
    repo_unifi.upsert_device(now, SW, "Switch", "usw", 0, {})
    nodes = {n["id"]: n for n in remote.get("/api/v2/topology").json()["nodes"]}
    assert nodes[SW]["parent"] == GW and nodes[SW]["detail"]["parent_guessed"] is True
    assert nodes[SW]["level"] == "critical"


def test_empty_db(clients):
    remote, _ = clients
    assert remote.get("/api/v2/clients").json() == {"items": []}
    assert remote.get("/api/v2/topology").json()["nodes"] == []


def test_topology_device_stats(clients):
    """Kennzahlen für die Seitenleiste: Kanalauslastung, Ports, CPU/Speicher; sonst null."""
    from nc.db import repo_unifi
    remote, _ = clients
    now = time.time()
    _seed(now)
    repo_unifi.upsert_device(now, AP, "AP 1.OG", "uap", 1, {
        "model": "U6-Pro", "radio_table_stats": [{"name": "wifi0", "cu_total": 12}, {"name": "wifi1", "cu_total": 47},
                                                 {"name": "wifi2", "cu_total": -1}]})
    repo_unifi.upsert_device(now, SW, "Switch EG", "usw", 1, {
        "model": "USW", "port_table": [{"port_idx": 1, "up": True}, {"port_idx": 2, "up": False},
                                       {"port_idx": 3, "up": True}]})
    repo_unifi.upsert_device(now, GW, "UDM Pro", "udm", 1, {"model": "UDMPRO", "system-stats": {"cpu": "23.5", "mem": 61}})
    nodes = {n["id"]: n for n in remote.get("/api/v2/topology").json()["nodes"]}
    assert nodes[AP]["detail"]["channel_util_pct"] == 47
    assert nodes[SW]["detail"]["ports_up"] == 2 and nodes[SW]["detail"]["ports_total"] == 3
    assert nodes[GW]["detail"]["cpu"] == 23.5 and nodes[GW]["detail"]["mem"] == 61
    # Ohne Quelle: Schlüssel vorhanden, Wert null
    assert nodes[AP]["detail"]["ports_up"] is None and nodes[SW]["detail"]["cpu"] is None
    assert nodes[SW]["detail"]["channel_util_pct"] is None


def test_topology_gateway_stats_fallback(clients):
    from nc.core import state
    remote, _ = clients
    now = time.time()
    _seed(now)
    state.gateway_health.update({"mac": GW, "cpu": 40.0, "mem": 70.0})
    nodes = {n["id"]: n for n in remote.get("/api/v2/topology").json()["nodes"]}
    assert nodes[GW]["detail"]["cpu"] == 40.0 and nodes[GW]["detail"]["mem"] == 70.0
