"""obs_dashboard against real Postgres (query_events_completed). Skipped unless CONSOLE_TEST_DATABASE_URL is set."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.obs_dashboard.overview import build_overview
from console_api.testing import make_ctx

NOW = datetime(2026, 12, 18, 12, 30, tzinfo=UTC)


async def _insert(
    db,
    qid: str,
    end: datetime,
    *,
    state="FINISHED",
    internal=False,
    user="alice",
    cpu=1.0,
    wall=1.0,
    source="console-ui",
    err=None,
) -> None:
    await db.execute(
        "INSERT INTO query_events (query_id, state, end_time, internal, user_name, source, cpu_s, wall_s, "
        "error_code, error_type, failure_message, sql, completed_seq) VALUES "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, nextval('query_events_completed_seq'))",
        qid,
        state,
        end,
        internal,
        user,
        source,
        cpu,
        wall,
        err,
        ("USER_ERROR" if err else None),
        ("boom" if err else None),
        "select 1",
    )


@pytest.mark.asyncio
async def test_overview_sql_against_postgres(pg_db):
    t = NOW - timedelta(minutes=10)
    await _insert(pg_db, "a1", t, cpu=2.0, wall=1.0)
    await _insert(pg_db, "a2", t, cpu=3.0, wall=3.0, user="bob", source="console-jobs")
    await _insert(pg_db, "a3", t, state="FAILED", cpu=0.5, wall=10.0, err="DIVISION_BY_ZERO")
    await _insert(pg_db, "a4", t, internal=True, cpu=100.0, wall=100.0, user="crawler")
    await _insert(pg_db, "a5", NOW - timedelta(days=3), wall=50.0)  # outside 24h
    # created-only row (no completed_seq) must not count
    await pg_db.execute(
        "INSERT INTO query_events (query_id, state, end_time, user_name) VALUES ('c1', 'RUNNING', %s, 'alice')", t
    )

    out = await build_overview(make_ctx(db=pg_db), "24h", now=NOW)
    k = out["kpis"]
    assert k["queries"] == 3
    assert k["failed"] == 1
    assert k["failure_rate"] == pytest.approx(1 / 3)
    assert k["active_users"] == 2
    # walls of the three in-window rows are 1, 3, 10 -> p95 (percentile_cont) = 3 + 0.9 * (10 - 3)
    assert k["p95_wall_s"] == pytest.approx(9.3)
    assert k["p50_wall_s"] == pytest.approx(3.0)
    assert out["top_users"] == [
        {"user_name": "bob", "cpu_s": 3.0, "queries": 1},
        {"user_name": "alice", "cpu_s": 2.5, "queries": 2},
    ]
    assert out["top_error_codes"] == [{"error_code": "DIVISION_BY_ZERO", "error_type": "USER_ERROR", "count": 1}]
    assert {s["source"]: s["queries"] for s in out["top_sources"]} == {"console-ui": 2, "console-jobs": 1}
    assert [r["query_id"] for r in out["recent_failures"]] == ["a3"]
    total = sum(b["total"] for b in out["queries_per_hour"])
    assert total == 3
    assert out["recent_failures"][0]["sql"] == "select 1"
