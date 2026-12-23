"""P10-D2: repo_lan_throughput.latest() ohne vollen Scan, Ergebnis wie bisher."""
import random
import time

OLD_SQL = """SELECT t.* FROM lan_throughput t
             JOIN (SELECT device_mac, IFNULL(port_idx, -1) AS p, MAX(ts) AS m
                   FROM lan_throughput GROUP BY device_mac, p) l
             ON t.device_mac = l.device_mac AND IFNULL(t.port_idx, -1) = l.p AND t.ts = l.m"""


def _old(device_mac=None, uplinks_only=False):
    from nc.db.conn import query
    sql, where, params = OLD_SQL, [], []
    if device_mac:
        where.append("t.device_mac = ?")
        params.append(device_mac)
    if uplinks_only:
        where.append("t.port_idx IS NULL")
    if where:
        sql += " WHERE " + " AND ".join(where)
    return [dict(r) for r in query(sql, tuple(params))]


def _key(rows):
    return sorted((r["device_mac"], -1 if r["port_idx"] is None else r["port_idx"], r["ts"], r["rx_bps"])
                  for r in rows)


def test_latest_matches_previous_query(nc_db):
    from nc.db import repo_lan_throughput as repo
    rnd = random.Random(7)
    macs = [f"aa:bb:cc:00:00:{i:02x}" for i in range(6)]
    samples = []
    for i in range(200):
        for m in macs:
            for p in rnd.sample([None, 1, 2, 3, 5, 8, 24], 3):
                samples.append({"ts": 1000 + i * 30 + rnd.choice([0, 0, 1]), "device_mac": m, "port_idx": p,
                                "rx_bps": rnd.random() * 1e6, "tx_bps": rnd.random() * 1e6, "link_mbps": 1000})
    # gleicher Zeitstempel doppelt: beide Zeilen wie bisher
    samples.append({"ts": 99_999, "device_mac": macs[0], "port_idx": 1, "rx_bps": 1.0, "tx_bps": 1.0, "link_mbps": 1000})
    samples.append({"ts": 99_999, "device_mac": macs[0], "port_idx": 1, "rx_bps": 2.0, "tx_bps": 2.0, "link_mbps": 1000})
    repo.insert(samples)

    assert repo.latest() and _key(repo.latest()) == _key(_old())
    assert _key(repo.latest(uplinks_only=True)) == _key(_old(uplinks_only=True))
    assert _key(repo.latest(device_mac=macs[0])) == _key(_old(device_mac=macs[0]))
    assert _key(repo.latest(device_mac=macs[1], uplinks_only=True)) == _key(_old(device_mac=macs[1], uplinks_only=True))
    assert repo.latest(device_mac="unbekannt") == []
    assert len([r for r in repo.latest(device_mac=macs[0]) if r["port_idx"] == 1]) == 2


def test_latest_empty(nc_db):
    from nc.db import repo_lan_throughput as repo
    assert repo.latest() == [] and repo.latest(uplinks_only=True) == []


def test_latest_is_fast_on_large_table(nc_db):
    from nc.db import repo_lan_throughput as repo
    from nc.db.conn import tx
    pairs = [(f"aa:bb:cc:00:01:{i:02x}", p) for i in range(10) for p in [None, *range(1, 10)]]
    with tx() as c:
        c.executemany("INSERT INTO lan_throughput (ts, device_mac, port_idx, rx_bps, tx_bps, link_mbps) "
                      "VALUES (?, ?, ?, 1, 1, 1000)", [(i * 30.0, m, p) for i in range(3000) for m, p in pairs])
    t = time.perf_counter()
    rows = repo.latest()
    new_s = time.perf_counter() - t
    t = time.perf_counter()
    _old()
    old_s = time.perf_counter() - t
    assert len(rows) == 100 and all(r["ts"] == 2999 * 30.0 for r in rows)
    assert new_s < old_s / 3
