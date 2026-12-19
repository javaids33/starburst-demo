"""obs_dashboard unit tests: FakeDb-scripted overview, range validation, gap-filled hourly series."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.obs_dashboard.overview import (
    ERRORS_SQL,
    HOURLY_SQL,
    KPI_SQL,
    RECENT_FAILURES_SQL,
    SOURCES_SQL,
    USERS_SQL,
    build_overview,
)
from console_api.testing import FakeDb, app_client, make_ctx

NOW = datetime(2026, 12, 18, 12, 30, tzinfo=UTC)


def _db() -> FakeDb:
    db = FakeDb()
    db.when(
        r"-- obs:kpis",
        [{"queries": 10, "failed": 2, "active_users": 3, "p50_wall_s": 1.5, "p95_wall_s": 9.25}],
    )
    db.when(
        r"-- obs:hourly",
        [
            {"bucket": datetime(2026, 12, 18, 10, tzinfo=UTC), "state": "FINISHED", "queries": 6},
            {"bucket": datetime(2026, 12, 18, 10, tzinfo=UTC), "state": "FAILED", "queries": 2},
            {"bucket": datetime(2026, 12, 18, 12, tzinfo=UTC), "state": "FINISHED", "queries": 2},
        ],
    )
    db.when(r"-- obs:errors", [{"error_code": "USER_ERROR", "error_type": "USER_ERROR", "count": 2}])
    db.when(r"-- obs:users", [{"user_name": "alice", "cpu_s": 12.5, "queries": 7}])
    db.when(r"-- obs:sources", [{"source": "console-ui", "queries": 8, "failed": 1}])
    db.when(
        r"-- obs:recent_failures",
        [
            {
                "query_id": "q1",
                "user_name": "alice",
                "source": "console-ui",
                "error_code": "USER_ERROR",
                "failure_message": "boom",
                "end_time": datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
                "wall_s": 0.4,
                "sql": "SELECT 1/0",
            }
        ],
    )
    return db


async def test_overview_shape_and_kpis():
    db = _db()
    ctx = make_ctx(db=db)
    out = await build_overview(ctx, "1h", now=NOW)
    assert out["since"] == "1h"
    assert out["kpis"] == {
        "queries": 10,
        "failed": 2,
        "failure_rate": pytest.approx(0.2),
        "p50_wall_s": 1.5,
        "p95_wall_s": 9.25,
        "active_users": 3,
    }
    assert out["top_error_codes"] == [{"error_code": "USER_ERROR", "error_type": "USER_ERROR", "count": 2}]
    assert out["top_users"] == [{"user_name": "alice", "cpu_s": 12.5, "queries": 7}]
    assert out["top_sources"] == [{"source": "console-ui", "queries": 8, "failed": 1}]
    assert out["recent_failures"][0]["query_id"] == "q1"
    assert out["recent_failures"][0]["end_time"] == "2026-12-18T12:00:00+00:00"


async def test_internal_filter_and_range_applied_to_every_panel():
    db = _db()
    await build_overview(make_ctx(db=db), "1h", now=NOW)
    tagged = [sql for sql, _ in db.executed]
    assert len(tagged) == 6
    for sql, args in db.executed:
        assert "NOT internal" in sql
        assert "FROM query_events_completed" in sql
        assert args == (NOW - timedelta(hours=1),)
    for marker in ("kpis", "hourly", "errors", "users", "sources", "recent_failures"):
        assert f"-- obs:{marker}" in " ".join(tagged)


async def test_hourly_series_is_gap_filled_and_bucketed():
    out = await build_overview(make_ctx(db=_db()), "1h", now=NOW)
    series = out["queries_per_hour"]
    # 1h window ending 12:30 -> buckets 11:00, 12:00 (hour floor of start 11:30 is 11:00)
    assert [b["bucket"] for b in series] == [
        "2026-12-18T11:00:00+00:00",
        "2026-12-18T12:00:00+00:00",
    ]
    assert series[0] == {"bucket": "2026-12-18T11:00:00+00:00", "total": 0, "failed": 0, "by_state": {}}
    assert series[1]["total"] == 2 and series[1]["failed"] == 0


async def test_hourly_counts_keep_states_and_failed():
    out = await build_overview(make_ctx(db=_db()), "24h", now=NOW)
    by_bucket = {b["bucket"]: b for b in out["queries_per_hour"]}
    b10 = by_bucket["2026-12-18T10:00:00+00:00"]
    assert b10 == {
        "bucket": "2026-12-18T10:00:00+00:00",
        "total": 8,
        "failed": 2,
        "by_state": {"FINISHED": 6, "FAILED": 2},
    }
    assert len(out["queries_per_hour"]) == 25  # 12:00 yesterday through 12:00 today, inclusive


async def test_empty_range_has_null_rates():
    db = FakeDb()  # no rules -> kpis row is empty
    out = await build_overview(make_ctx(db=db), "1h", now=NOW)
    assert out["kpis"]["queries"] == 0
    assert out["kpis"]["failure_rate"] is None
    assert out["kpis"]["p95_wall_s"] is None
    assert out["top_users"] == []
    assert out["recent_failures"] == []


@pytest.mark.parametrize("bad", ["soon", "99999d", "2099-01-01T00:00:00Z", "1000y"])
async def test_invalid_or_too_long_range_rejected(bad):
    with pytest.raises(ValueError):
        await build_overview(make_ctx(db=FakeDb()), bad, now=NOW)


async def test_route_returns_json_and_400_on_bad_range():
    async with app_client(["obs_dashboard"], db=_db(), user="alice") as client:
        r = await client.get("/api/v1/obs_dashboard/overview", params={"since": "7d"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["since"] == "7d"
        assert body["kpis"]["queries"] == 10
        assert len(body["queries_per_hour"]) > 24 * 6
        r2 = await client.get("/api/v1/obs_dashboard/overview", params={"since": "forever"})
        assert r2.status_code == 400


async def test_root_alias_without_trailing_slash_and_default_range():
    async with app_client(["obs_dashboard"], db=_db()) as client:
        r = await client.get("/api/v1/obs_dashboard/overview")
        assert r.status_code == 200
        assert r.json()["since"] == "24h"


def test_sql_constants_are_read_only_and_internal_safe():
    for sql in (KPI_SQL, HOURLY_SQL, ERRORS_SQL, USERS_SQL, SOURCES_SQL, RECENT_FAILURES_SQL):
        upper = sql.upper()
        assert "NOT INTERNAL" in upper
        assert not any(w in upper for w in ("INSERT ", "UPDATE ", "DELETE ", "CREATE ", "DROP "))


async def test_platform_sources_excluded_by_default_and_togglable():
    db = _db()
    await build_overview(make_ctx(db=db), "1h", now=NOW)
    assert all("NOT LIKE 'console-%%'" in sql for sql, _ in db.executed)
    assert "/*SCOPE*/" not in db.executed[0][0]
    db2 = _db()
    out = await build_overview(make_ctx(db=db2), "1h", now=NOW, exclude_platform=False)
    assert out["exclude_platform"] is False
    assert all("console-" not in sql and "/*SCOPE*/" not in sql for sql, _ in db2.executed)
