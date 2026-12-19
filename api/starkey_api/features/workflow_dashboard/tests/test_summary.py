"""workflow_dashboard unit tests: FakeDb-scripted summary, SQL shape (internal filter, run-tag join), window checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.features.workflow_dashboard.summary import (
    HELD_NODES_SQL,
    HOURLY_SQL,
    JOB_STATS_SQL,
    PRESENCE_SQL,
    build_summary,
)
from starkey_api.testing import FakeDb, app_client, make_ctx

NOW = datetime(2026, 12, 18, 12, 30, tzinfo=UTC)
JOB_A = "11111111-1111-1111-1111-111111111111"
JOB_B = "22222222-2222-2222-2222-222222222222"
DAG_ID = "33333333-3333-3333-3333-333333333333"


def _db(*, schedules: bool = False, cost: bool = False) -> FakeDb:
    db = FakeDb()
    db.when(r"-- wd:presence", [{"schedules": schedules, "cost": cost}])
    db.when(
        r"-- wd:hourly",
        [
            {"bucket": datetime(2026, 12, 18, 10, tzinfo=UTC), "kind": "job", "state": "succeeded", "runs": 3},
            {"bucket": datetime(2026, 12, 18, 10, tzinfo=UTC), "kind": "job", "state": "failed", "runs": 2},
            {"bucket": datetime(2026, 12, 18, 12, tzinfo=UTC), "kind": "dag", "state": "held", "runs": 1},
            {"bucket": datetime(2026, 12, 18, 12, tzinfo=UTC), "kind": "dag", "state": "succeeded", "runs": 1},
        ],
    )
    db.when(
        r"-- wd:job_stats",
        [
            {
                "job_id": JOB_A,
                "job_name": "load_orders",
                "runs": 5,
                "failed": 2,
                "p50_s": 12.5,
                "p95_s": 40.0,
                "last_error": "Division by zero",
                "last_failed_at": datetime(2026, 12, 18, 11, 0, tzinfo=UTC),
            },
            {
                "job_id": JOB_B,
                "job_name": "refresh_mv",
                "runs": 4,
                "failed": 0,
                "p50_s": 3.0,
                "p95_s": 4.0,
                "last_error": None,
                "last_failed_at": None,
            },
        ],
    )
    db.when(
        r"-- wd:held_workflows",
        [
            {
                "dag_id": DAG_ID,
                "dag_name": "daily_mart",
                "held_runs": 1,
                "held_nodes": 1,
                "last_started_at": datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
                "latest_run_id": "run-9",
            }
        ],
    )
    db.when(
        r"-- wd:held_nodes",
        [
            {
                "run_id": "run-9",
                "dag_id": DAG_ID,
                "dag_name": "daily_mart",
                "node_key": "orders_fact",
                "job_name": "build_orders",
                "hold_reason": "held: upstream extract (extract_orders) failed in run r1: timeout",
                "started_at": None,
                "run_started_at": datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
            }
        ],
    )
    db.when(
        r"-- wd:cost_workflows",
        [
            {
                "kind": "job",
                "id": JOB_A,
                "name": "load_orders",
                "runs": 5,
                "failed": 2,
                "queries": 7,
                "cpu_s": 120.5,
                "physical_input_bytes": 1024,
                "written_bytes": 512,
                "cost_usd": 0.25 if cost else None,
            },
            {
                "kind": "dag",
                "id": DAG_ID,
                "name": "daily_mart",
                "runs": 1,
                "failed": 0,
                "queries": 4,
                "cpu_s": 30.0,
                "physical_input_bytes": 2048,
                "written_bytes": 0,
                "cost_usd": None,
            },
        ],
    )
    db.when(
        r"-- wd:schedule_misses",
        [
            {
                "schedule_id": "s1",
                "schedule_name": "nightly",
                "target_type": "dag",
                "target_name": "daily_mart",
                "misses": 2,
                "last_scheduled_for": datetime(2026, 12, 18, 3, 0, tzinfo=UTC),
            }
        ],
    )
    return db


async def test_summary_counts_and_rollups():
    out = await build_summary(make_ctx(db=_db(schedules=True, cost=True)), "24h", now=NOW)
    assert out["window"] == "24h"
    assert out["totals"] == {
        "runs": 7,
        "by_state": {"succeeded": 4, "failed": 2, "held": 1},
        "failed": 2,
        "failure_rate": pytest.approx(2 / 7),
        "held": 1,
    }
    assert out["by_kind"]["jobs"] == {"runs": 5, "by_state": {"succeeded": 3, "failed": 2}}
    assert out["by_kind"]["dags"] == {"runs": 2, "by_state": {"held": 1, "succeeded": 1}}
    assert out["failing_jobs"] == [
        {
            "job_id": JOB_A,
            "job_name": "load_orders",
            "runs": 5,
            "failed": 2,
            "last_error": "Division by zero",
            "last_failed_at": "2026-12-18T11:00:00+00:00",
        }
    ]
    assert [d["job_name"] for d in out["job_durations"]] == ["load_orders", "refresh_mv"]
    assert out["job_durations"][0]["p95_s"] == 40.0
    assert out["held_workflows"][0]["dag_name"] == "daily_mart"
    assert out["held_nodes"][0]["hold_reason"].startswith("held: upstream extract")
    assert out["schedule_misses"]["available"] is True
    assert out["schedule_misses"]["items"][0]["misses"] == 2
    assert out["cost_available"] is True
    assert out["workflows"][0] == {
        "kind": "job",
        "id": JOB_A,
        "name": "load_orders",
        "runs": 5,
        "failed": 2,
        "queries": 7,
        "cpu_s": 120.5,
        "physical_input_bytes": 1024,
        "written_bytes": 512,
        "cost_usd": 0.25,
    }
    assert out["workflows"][1]["cost_usd"] is None


async def test_hourly_is_gap_filled_and_combines_kinds():
    out = await build_summary(make_ctx(db=_db()), "1h", now=NOW)
    series = out["hourly"]
    assert [b["bucket"] for b in series] == ["2026-12-18T11:00:00+00:00", "2026-12-18T12:00:00+00:00"]
    assert series[0] == {"bucket": "2026-12-18T11:00:00+00:00", "total": 0, "by_state": {}}
    assert series[1]["by_state"] == {"held": 1, "succeeded": 1}


async def test_empty_state_renders_with_no_rows():
    out = await build_summary(make_ctx(db=FakeDb()), "24h", now=NOW)
    assert out["totals"]["runs"] == 0
    assert out["totals"]["failure_rate"] is None
    assert out["failing_jobs"] == []
    assert out["job_durations"] == []
    assert out["held_workflows"] == [] and out["held_nodes"] == []
    assert out["workflows"] == []
    assert out["schedule_misses"] == {"available": False, "items": []}
    assert out["cost_available"] is False
    assert len(out["hourly"]) == 25


async def test_schedule_misses_skipped_when_view_absent():
    db = _db(schedules=False)
    await build_summary(make_ctx(db=db), "24h", now=NOW)
    assert not db.calls(r"schedule_misses")


async def test_run_tag_join_and_internal_filter_in_sql():
    db = _db(cost=True)
    await build_summary(make_ctx(db=db), "24h", now=NOW)
    cost = db.calls(r"-- wd:cost_workflows")
    assert len(cost) == 1
    sql, args = cost[0]
    assert "client_tags @> ARRAY['run:' || r.run_id::text]" in sql
    assert "client_tags && ARRAY['dagrun:' || r.run_id::text, 'run:' || r.run_id::text]" in sql
    assert "NOT q.internal" in sql and "FROM query_events_completed q" in sql
    assert "LEFT JOIN cost_model_query_v cm ON cm.query_id = q.query_id" in sql
    assert args == (NOW - timedelta(hours=24), NOW - timedelta(hours=24))


async def test_cost_join_omitted_when_cost_model_absent():
    db = _db(cost=False)
    await build_summary(make_ctx(db=db), "24h", now=NOW)
    sql, _ = db.calls(r"-- wd:cost_workflows")[0]
    assert "cost_model_query_v" not in sql
    assert "NULL::double precision AS cost_usd" in sql


async def test_window_bounds_applied_to_every_panel():
    db = _db(schedules=True)
    start = NOW - timedelta(hours=24)
    await build_summary(make_ctx(db=db), "24h", now=NOW)
    for tag in ("hourly", "job_stats", "held_workflows", "held_nodes", "schedule_misses", "cost_workflows"):
        for _sql, args in db.calls(rf"-- wd:{tag}\b"):
            assert all(a == start for a in args), tag
    for sql in (HOURLY_SQL, JOB_STATS_SQL, HELD_NODES_SQL, PRESENCE_SQL):
        assert "-- wd:" in sql


@pytest.mark.parametrize("bad", ["soon", "99999d", "2099-01-01T00:00:00Z", "1000y"])
async def test_invalid_or_too_long_window_rejected(bad):
    with pytest.raises(ValueError):
        await build_summary(make_ctx(db=FakeDb()), bad, now=NOW)


async def test_route_returns_json_and_400_on_bad_window():
    async with app_client(
        ["jobs", "dags", "workflow_dashboard"], db=_db(schedules=True, cost=True), user="alice", run_migrations=False
    ) as client:
        r = await client.get("/api/v1/workflow_dashboard/summary", params={"window": "7d"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["window"] == "7d"
        assert body["totals"]["runs"] == 7
        r2 = await client.get("/api/v1/workflow_dashboard/summary", params={"window": "forever"})
        assert r2.status_code == 400
