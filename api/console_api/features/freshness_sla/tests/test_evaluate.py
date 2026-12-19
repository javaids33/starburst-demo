from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from console_api.features.freshness_sla.evaluate import evaluate, evaluate_daily_by, evaluate_max_age

NY = ZoneInfo("America/New_York")


def ny(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=NY).astimezone(UTC)


def test_max_age_states():
    t0 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    assert evaluate_max_age(t0, 1, t0 + timedelta(seconds=30))[0] == "ok"
    assert evaluate_max_age(t0, 1, t0 + timedelta(seconds=49))[0] == "at_risk"
    assert evaluate_max_age(t0, 1, t0 + timedelta(seconds=60))[0] == "at_risk"
    assert evaluate_max_age(t0, 1, t0 + timedelta(seconds=61))[0] == "breached"
    assert evaluate_max_age(None, 1, t0)[0] == "unknown"


def test_daily_by_acceptance():
    now = ny(2026, 12, 18, 6, 10)
    assert evaluate_daily_by(ny(2026, 12, 17, 8), time(6), "America/New_York", 0, now)[0] == "breached"
    assert evaluate_daily_by(ny(2026, 12, 18, 5, 30), time(6), "America/New_York", 0, now)[0] == "ok"


def test_daily_by_grace_and_persistence():
    tz = "America/New_York"
    last = ny(2026, 12, 17, 8)
    assert evaluate_daily_by(last, time(6), tz, 30, ny(2026, 12, 18, 6, 10))[0] == "at_risk"
    assert evaluate_daily_by(last, time(6), tz, 30, ny(2026, 12, 18, 6, 31))[0] == "breached"
    # breach persists past midnight until data arrives
    assert evaluate_daily_by(last, time(6), tz, 0, ny(2026, 12, 19, 3))[0] == "breached"
    # before the deadline, data from yesterday morning is ok, then at_risk in the last 20% (after 04:48)
    last = ny(2026, 12, 17, 5)
    assert evaluate_daily_by(last, time(6), tz, 0, ny(2026, 12, 18, 2))[0] == "ok"
    assert evaluate_daily_by(last, time(6), tz, 0, ny(2026, 12, 18, 5, 0))[0] == "at_risk"


def test_daily_by_dst_spring_forward_day():
    # 2026-03-08: clocks jump 02:00 -> 03:00 in New York. Deadline 06:00 local is 10:00 UTC (EDT).
    tz = "America/New_York"
    assert ny(2026, 3, 8, 6).hour == 10
    just_before = datetime(2026, 3, 8, 9, 59, tzinfo=UTC)
    just_after = datetime(2026, 3, 8, 10, 1, tzinfo=UTC)
    stale = ny(2026, 3, 7, 8)
    assert evaluate_daily_by(stale, time(6), tz, 0, just_before)[0] == "at_risk"
    assert evaluate_daily_by(stale, time(6), tz, 0, just_after)[0] == "breached"
    assert evaluate_daily_by(ny(2026, 3, 8, 5, 30), time(6), tz, 0, just_after)[0] == "ok"


def test_daily_by_dst_fall_back_day():
    # 2026-11-01: 25h day; 06:00 local is 11:00 UTC (EST).
    tz = "America/New_York"
    assert ny(2026, 11, 1, 6).hour == 11
    stale = ny(2026, 10, 31, 8)
    assert evaluate_daily_by(stale, time(6), tz, 0, datetime(2026, 11, 1, 10, 59, tzinfo=UTC))[0] == "at_risk"
    assert evaluate_daily_by(stale, time(6), tz, 0, datetime(2026, 11, 1, 11, 1, tzinfo=UTC))[0] == "breached"
    # an update at 00:30 local on the 25h day counts for that day's deadline
    after = datetime(2026, 11, 1, 11, 1, tzinfo=UTC)
    assert evaluate_daily_by(ny(2026, 11, 1, 0, 30), time(6), tz, 0, after)[0] == "ok"


def test_dispatch_and_unknown():
    sla = {"kind": "daily_by", "deadline_time": "06:00:00", "tz": "UTC", "grace_minutes": 0}
    assert evaluate(sla, None, datetime(2026, 1, 1, tzinfo=UTC))[0] == "unknown"
    naive = datetime(2026, 1, 1, 5)
    assert evaluate(sla, naive, datetime(2026, 1, 1, 7, tzinfo=UTC))[0] == "ok"
