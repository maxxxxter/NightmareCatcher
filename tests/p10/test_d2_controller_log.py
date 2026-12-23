"""P10-D2: Controller-Log und Alarme nach Server-Neustart nicht erneut melden."""
import time


def _logs(base_ms):
    return [{"_id": "l1", "key": "EVT_SW_Lost_Contact", "msg": "Switch lost contact", "sw_name": "SW",
             "time": base_ms},
            {"_id": "l2", "key": "EVT_GW_WANTransition", "msg": "WAN offline", "gw_name": "UDM",
             "time": base_ms + 1000}]


def _alarms(base_ms, with_time=True):
    a = {"_id": "a1", "key": "EVT_SW_StpPortBlocking", "msg": "STP port blocking", "sw_name": "SW"}
    if with_time:
        a["time"] = base_ms + 2000
    return [a]


def test_restart_does_not_repeat_logs_and_alarms(nc_db):
    from nc.collectors import controller_log
    from nc.db import repo_events
    base = int((time.time() + 5) * 1000)
    controller_log.scan_controller_logs(_logs(base), _alarms(base), time.time())
    assert len(repo_events.since(0)) == 3

    controller_log.reset()           # Server-Neustart: Speicher leer, DB bleibt
    controller_log.scan_controller_logs(_logs(base), _alarms(base), time.time())
    assert len(repo_events.since(0)) == 3

    # ein wirklich neuer Eintrag nach dem Neustart kommt durch
    new = [{"_id": "l3", "key": "EVT_SW_Disconnected", "msg": "Switch disconnect", "sw_name": "SW",
            "time": base + 10_000}]
    controller_log.scan_controller_logs(_logs(base) + new, _alarms(base), time.time())
    evs = repo_events.since(0)
    assert len(evs) == 4 and repo_events.get(evs[-1]["id"])["detail"]["id"] == "l3"


def test_empty_db_skips_entries_from_before_start(nc_db):
    from nc.collectors import controller_log
    from nc.db import repo_events
    controller_log.reset()
    old = int((time.time() - 600) * 1000)
    controller_log.scan_controller_logs(_logs(old), _alarms(old), time.time())
    assert repo_events.since(0) == []
    fresh = int((time.time() + 5) * 1000)
    controller_log.scan_controller_logs(
        [{"_id": "n1", "key": "EVT_SW_Lost_Contact", "msg": "lost contact", "time": fresh}], [], time.time())
    assert [repo_events.get(e["id"])["detail"]["id"] for e in repo_events.since(0)] == ["n1"]


def test_alarm_without_time_deduplicated_by_id_in_db(nc_db):
    from nc.collectors import controller_log
    from nc.db import repo_events
    controller_log.scan_controller_logs([], _alarms(0, with_time=False), time.time())
    assert [e["severity"] for e in repo_events.since(0)] == ["critical"]
    controller_log.reset()
    controller_log.scan_controller_logs([], _alarms(0, with_time=False), time.time())
    assert len(repo_events.since(0)) == 1
