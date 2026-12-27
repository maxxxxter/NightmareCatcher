"""Startet einen Server mit leerer DB und fünf UniFi-Geräten (für E2E-Test und Bilder).

    python tests/settings/_serve.py <db-pfad> [port]
"""
import os
import sys
import time
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[2])
sys.path[:0] = [ROOT + "/server", ROOT + "/common"]
os.environ["NETDIAG_CONFIG"] = "/nonexistent.yaml"
os.environ["NC_NO_LOOPS"] = "1"
db_path = sys.argv[1]
from nc import db
from nc.core.config import Config
from nc.settings import store

db.init(db_path)
store.seed_from_bootstrap(Config())
from nc.db import repo_unifi

now = time.time()
for mac, name, t, ip in [("aa:00:00:00:00:01", "Switch Keller", "usw", "192.168.1.2"),
                          ("aa:00:00:00:00:02", "AP EG Flur", "uap", "192.168.1.10"),
                          ("aa:00:00:00:00:03", "AP 1.OG", "uap", "192.168.1.11"),
                          ("aa:00:00:00:00:04", "Switch Büro", "usw", "192.168.1.3"),
                          ("aa:00:00:00:00:05", "UDM Pro", "ugw", "192.168.1.1")]:
    repo_unifi.upsert_device(now, mac, name, t, 1, {"ip": ip, "model": "U6"})
# P11: Stufe 2 (der Test prüft auch Zugriffe "von anderen Geräten") und eine lokale Sitzung,
# deren Geheimnis als erste Zeile "SESSION <wert>" ausgegeben wird (Cookie nc_session).
store.update({"server_module_enabled": True})
from nc.core import session
print(f"SESSION {session.issue_session()}", flush=True)
import uvicorn
from nc.app import create_app

app = create_app(start_loops=False, init_db=False)
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]) if len(sys.argv) > 2 else 8765, log_level="warning")
