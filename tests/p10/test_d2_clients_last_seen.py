"""P10-D2: nachgelieferte Agent-Meldungen setzen last_seen nicht zurück."""


def test_older_seen_ts_does_not_lower_last_seen(nc_db):
    from nc.db import repo_clients
    assert repo_clients.upsert("aa:bb", seen_ts=2000.0, name="PC") is True
    assert repo_clients.upsert("aa:bb", seen_ts=1500.0, ip="10.0.0.5") is False   # Nachlieferung
    c = repo_clients.get("aa:bb")
    assert c["last_seen"] == 2000.0 and c["ip"] == "10.0.0.5"
    repo_clients.upsert("aa:bb", seen_ts=2500.0)
    assert repo_clients.get("aa:bb")["last_seen"] == 2500.0


def test_ingest_backfill_keeps_last_seen(clients):
    from nc.db import repo_clients
    remote, _ = clients
    base = {"device_name": "PC-Nachlieferung", "floor": "EG", "connection_type": "LAN",
            "mac": "de:ad:be:ef:00:99", "measurements": [], "events": []}
    import time
    now = time.time()
    for ts in (now, now - 600):
        r = remote.post("/api/report", json={**base, "ts": ts})
        assert r.status_code < 300, r.text
    row = repo_clients.get("de:ad:be:ef:00:99")
    assert row is not None and abs(row["last_seen"] - now) < 1
