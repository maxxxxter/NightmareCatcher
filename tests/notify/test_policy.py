import time

from nc.notify import policy


def _at(h, m):
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))


def test_parse_hhmm():
    assert policy.parse_hhmm("22:30") == 1350
    assert policy.parse_hhmm("7:05") == 425
    assert policy.parse_hhmm("") is None and policy.parse_hhmm("25:00") is None and policy.parse_hhmm("x") is None


def test_quiet_hours_over_midnight():
    s = {"notify_quiet_hours_start": "22:00", "notify_quiet_hours_end": "07:00"}
    assert policy.in_quiet_hours(s, _at(23, 0)) and policy.in_quiet_hours(s, _at(3, 0))
    assert not policy.in_quiet_hours(s, _at(7, 0)) and not policy.in_quiet_hours(s, _at(12, 0))


def test_quiet_hours_same_day_and_off():
    s = {"notify_quiet_hours_start": "12:00", "notify_quiet_hours_end": "14:00"}
    assert policy.in_quiet_hours(s, _at(13, 0)) and not policy.in_quiet_hours(s, _at(14, 0))
    assert not policy.in_quiet_hours({"notify_quiet_hours_start": "", "notify_quiet_hours_end": "07:00"}, _at(3, 0))


def test_event_qualifies():
    s = {"notify_min_severity": "warning", "monitor_wifi": True}
    assert policy.event_qualifies({"severity": "warning", "category": "wifi_quality"}, s)
    assert not policy.event_qualifies({"severity": "info", "category": "wifi_quality"}, s)
    assert not policy.event_qualifies({"severity": "critical", "category": "user_marker"}, s)
    assert not policy.event_qualifies({"severity": "critical", "category": "notify_failed"}, s)
    assert not policy.event_qualifies({"severity": "critical", "category": "wifi_quality"}, {**s, "monitor_wifi": False})
