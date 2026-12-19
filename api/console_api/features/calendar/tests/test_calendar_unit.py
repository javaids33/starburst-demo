from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

from console_api.features.calendar import engine
from console_api.testing import FakeDb, app_client

NOW = datetime(2025, 1, 10, 12, 0, tzinfo=UTC)


def sched(name="s", cron="0 * * * *", tz="UTC", dur=None, sid=None, created=datetime(2024, 1, 1, tzinfo=UTC)):
    return {"id": sid or name, "name": name, "target_type": "job", "cron": cron, "timezone": tz,
            "est_duration_s": dur, "created_at": created}


def test_hourly_is_24_per_day_with_real_past_states():
    s = sched()
    day0, day1 = datetime(2025, 1, 10, tzinfo=UTC), datetime(2025, 1, 11, tzinfo=UTC)
    fires = [
        {"schedule_id": "s", "scheduled_for": datetime(2025, 1, 10, 3, tzinfo=UTC),
         "state": "failed", "duration_s": 42},
        {"schedule_id": "s", "scheduled_for": datetime(2025, 1, 10, 4, tzinfo=UTC),
         "state": "succeeded", "duration_s": None},
    ]
    occ = engine.build_occurrences([s], fires, day0, day1, NOW)
    assert len(occ) == 24
    by = {o["start"].hour: o for o in occ}
    assert by[3]["state"] == "failed" and (by[3]["end"] - by[3]["start"]).total_seconds() == 42
    assert by[4]["state"] == "succeeded"
    assert by[5]["state"] == "skipped"  # past, no fire
    assert by[13]["state"] == "planned" and (by[13]["end"] - by[13]["start"]).total_seconds() == 300


def test_dst_spring_forward_and_fall_back():
    # New York 02:30 daily; 2025-03-09 is spring forward, still one occurrence per local day
    s = sched(cron="0 9 * * *", tz="America/New_York")
    occ = engine.build_occurrences([s], [], datetime(2025, 3, 8, tzinfo=UTC), datetime(2025, 3, 11, tzinfo=UTC), NOW)
    assert [o["start"].hour for o in occ] == [14, 13, 13]  # EST then EDT
    s2 = sched(cron="0 * * * *", tz="America/New_York")
    occ = engine.build_occurrences([s2], [], datetime(2025, 3, 9, 5, tzinfo=UTC),
                                   datetime(2025, 3, 10, 4, tzinfo=UTC), NOW)
    assert len(occ) == 23  # local day is 23h long
    occ = engine.build_occurrences([s2], [], datetime(2025, 11, 2, 4, tzinfo=UTC),
                                   datetime(2025, 11, 3, 5, tzinfo=UTC), NOW)
    assert len(occ) == 25


def test_created_at_excludes_earlier_slots():
    s = sched(created=datetime(2025, 1, 10, 6, 30, tzinfo=UTC))
    occ = engine.build_occurrences([s], [], datetime(2025, 1, 10, tzinfo=UTC), datetime(2025, 1, 11, tzinfo=UTC), NOW)
    assert len(occ) == 17 and occ[0]["start"].hour == 7


def test_cap():
    s = sched(cron="* * * * *")
    try:
        engine.build_occurrences([s], [], datetime(2025, 1, 10, tzinfo=UTC), datetime(2025, 1, 15, tzinfo=UTC), NOW,
                                   cap=100)
    except engine.TooManyOccurrences:
        return
    raise AssertionError("expected cap")


def test_every_minute_collapses_per_hour_and_keeps_others():
    ss = [sched(name="mv", cron="* * * * *", dur=60), sched(name="daily", cron="0 6 * * *")]
    a, b = datetime(2025, 1, 12, tzinfo=UTC), datetime(2025, 1, 19, tzinfo=UTC)
    occ = engine.build_occurrences(ss, [], a, b, NOW, collapse_over=engine.COLLAPSE_OVER)
    mv = [o for o in occ if o["name"] == "mv"]
    assert len(mv) == 7 * 24 and all(o["count"] == 60 and o["collapsed"] for o in mv)
    assert len([o for o in occ if o["name"] == "daily"]) == 7
    # conflicts use raw expansion, so unaffected
    raw = engine.build_occurrences(ss, [], a, b, NOW)
    assert len(raw) == 7 * 24 * 60 + 7


def test_three_simultaneous_jobs_one_conflict():
    ss = [sched(name=f"j{i}", cron="0 3 * * *", dur=600) for i in range(3)] + [
        sched(name="other", cron="30 3 * * *", dur=60)]
    occ = engine.build_occurrences(ss, [], datetime(2025, 1, 11, tzinfo=UTC), datetime(2025, 1, 12, tzinfo=UTC), NOW)
    c = engine.find_conflicts(occ, 3)
    assert len(c) == 1 and c[0]["concurrency"] == 3 and c[0]["names"] == ["j0", "j1", "j2"]
    assert (c[0]["end"] - c[0]["start"]).total_seconds() == 600
    assert engine.find_conflicts(occ, 4) == []


def test_back_to_back_is_not_overlap():
    ss = [sched(name="a", cron="0 3 * * *", dur=600), sched(name="b", cron="10 3 * * *", dur=600),
          sched(name="c", cron="20 3 * * *", dur=600)]
    occ = engine.build_occurrences(ss, [], datetime(2025, 1, 11, tzinfo=UTC), datetime(2025, 1, 12, tzinfo=UTC), NOW)
    assert engine.find_conflicts(occ, 2) == []


def _rows(fp, gaps_s, user="alice", source="airflow"):
    t = datetime(2025, 1, 1, 0, 7, tzinfo=UTC)
    out = [t]
    for g in gaps_s:
        t = t + timedelta(seconds=g)
        out.append(t)
    return [{"fingerprint": fp, "user_name": user, "source": source, "sql": "select 1", "ts": x} for x in out]


def test_detection_hourly_vs_random():
    rnd = random.Random(1)
    rows = _rows("hourly", [3600 + rnd.randint(-60, 60) for _ in range(9)]) + _rows(
        "random", [rnd.randint(60, 20000) for _ in range(9)]) + _rows("few", [3600] * 3)
    d = engine.detect_periodic(rows)
    assert [x["fingerprint"] for x in d] == ["hourly"]
    assert d[0]["interval_s"] in range(3500, 3700) and d[0]["suggested_cron"] == "7 * * * *"
    assert d[0]["user"] == "alice" and d[0]["sample_sql"] == "select 1"


def test_detection_groups_by_user_and_suggests():
    rows = _rows("f", [86400] * 6, user="a") + _rows("f", [86400] * 2, user="b")
    d = engine.detect_periodic(rows)
    assert len(d) == 1 and d[0]["suggested_cron"] == "7 0 * * *"
    assert engine.suggest_cron(900, [NOW]) == "*/15 * * * *"
    assert engine.suggest_cron(7 * 60, [NOW]) is None


async def test_api_occurrences_conflicts_next_413_detected():
    s = [sched(name=f"j{i}", cron="0 3 * * *", dur=600, sid=f"id{i}") for i in range(3)]
    db = FakeDb().when(r"FROM schedules_schedules", s).when(r"FROM schedules_fires_v", [])
    async with app_client(["schedules", "calendar"], db=db, user="alice", run_migrations=False) as c:
        p = {"from": "2030-01-01T00:00:00Z", "to": "2030-01-02T00:00:00Z"}
        for path in ("/api/v1/calendar/occurrences", "/api/v1/calendar"):
            r = await c.get(path, params=p)
            assert r.status_code == 200, r.text
            assert r.json()["total"] == 3 and r.json()["items"][0]["state"] == "planned"
        r = await c.get("/api/v1/calendar/conflicts", params=p)
        assert r.json()["total"] == 1 and r.json()["items"][0]["concurrency"] == 3
        r = await c.get("/api/v1/calendar/next", params={"limit": 4})
        assert len(r.json()["items"]) == 4
        assert (await c.get("/api/v1/calendar/occurrences", params={"from": "2030-01-02T00:00:00Z",
                                                                   "to": "2030-01-01T00:00:00Z"})).status_code == 422

    db = FakeDb().when(r"FROM schedules_schedules", [sched(cron="* * * * *")]).when(r"FROM schedules_fires_v", [])
    async with app_client(["schedules", "calendar"], db=db, user="alice", run_migrations=False) as c:
        r = await c.get("/api/v1/calendar/occurrences", params={
            "from": "2030-01-01T00:00:00Z", "to": "2030-01-10T00:00:00Z"})
        assert r.status_code == 200
        assert r.json()["total"] == 9 * 24 and r.json()["items"][0]["count"] == 60
        old = engine.MAX_OCCURRENCES
        engine.MAX_OCCURRENCES = 100
        try:
            r = await c.get("/api/v1/calendar/conflicts", params={
                "from": "2030-01-01T00:00:00Z", "to": "2030-01-10T00:00:00Z"})
            assert r.status_code == 413
        finally:
            engine.MAX_OCCURRENCES = old

    db = FakeDb().when(r"FROM query_events", _rows("hourly", [3600] * 8))
    async with app_client(["schedules", "calendar"], db=db, user="alice", run_migrations=False) as c:
        r = await c.get("/api/v1/calendar/detected")
        assert r.json()["total"] == 1 and r.json()["items"][0]["interval_s"] == 3600
        r = await c.post("/api/v1/calendar/detected/hourly/adopt", json={})
        assert r.status_code == 201
        assert db.calls(r"INSERT INTO calendar_adopted")
