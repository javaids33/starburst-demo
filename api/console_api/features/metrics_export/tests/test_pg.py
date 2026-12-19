"""Real-Postgres check of the exporter SQL (percentile_cont, windows, internal filter, incidents view).

Runs only when CONSOLE_TEST_DATABASE_URL is set; the schema is throwaway and dropped on exit.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from console_api.features.cluster_overview.service import ClusterOverviewService
from console_api.testing.db import app_client, make_ctx

pytestmark = pytest.mark.pg_features("cluster_overview", "incidents")


async def _insert_query(db, qid: str, state: str, wall: float, *, internal=False, ended_ago_min=0) -> None:
    end = datetime.now(UTC) - timedelta(minutes=ended_ago_min)
    await db.execute(
        "INSERT INTO query_events (query_id, state, internal, create_time, end_time, wall_s) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        qid,
        state,
        internal,
        end - timedelta(seconds=wall),
        end,
        wall,
    )


async def test_exposition_from_real_tables(pg_db):
    now = datetime.now(UTC)
    await pg_db.execute(
        "INSERT INTO cluster_overview_samples (ts, active_nodes, running, queued, blocked, heap_used_bytes, up) "
        "VALUES (%s, 3, 2, 1, 0, 500, true)",
        now,
    )
    for i, wall in enumerate([1, 2, 3, 4]):
        await _insert_query(pg_db, f"fin_{i}", "FINISHED", wall)
    await _insert_query(pg_db, "fail_1", "FAILED", 10)
    await _insert_query(pg_db, "internal_fail", "FAILED", 999, internal=True)  # excluded: crawler/probe
    await _insert_query(pg_db, "old_ok", "FINISHED", 500, ended_ago_min=30)  # excluded: outside the window
    await pg_db.execute(
        "INSERT INTO incidents_incidents (kind, title, dedup_key, status) VALUES "
        "('run_failed', 'open one', 'k1', 'open'), ('run_failed', 'done', 'k2', 'resolved')"
    )

    ctx = make_ctx(db=pg_db)
    ctx.registry.register("service", "cluster_overview", ClusterOverviewService(pg_db))
    async with app_client(["metrics_export"], ctx=ctx) as client:
        resp = await client.get("/api/v1/metrics_export/prometheus")
    assert resp.status_code == 200, resp.text
    body = resp.text

    assert "console_trino_up 1\n" in body
    assert 'console_trino_queries{state="running"} 2\n' in body
    assert 'console_trino_queries{state="queued"} 1\n' in body
    assert "console_trino_active_nodes 3\n" in body
    assert "console_trino_heap_used_bytes 500\n" in body
    assert 'console_query_events_total{state="finished"} 4\n' in body
    assert 'console_query_events_total{state="failed"} 1\n' in body
    assert "console_query_failure_ratio 0.2\n" in body
    assert "console_incidents_open 1\n" in body
    # wall values in the window are 1,2,3,4,10 -> p95 by linear interpolation is 8.8
    p95 = [ln for ln in body.splitlines() if ln.startswith('console_query_wall_seconds{quantile="0.95"}')]
    assert len(p95) == 1 and abs(float(p95[0].rsplit(" ", 1)[1]) - 8.8) < 1e-9
