# ruff: noqa: E501  (long literal SQL seed statements)
"""workflow_dashboard against real Postgres (throwaway schema): seeded runs, query tags and cost join.

Needs CONSOLE_TEST_DATABASE_URL; skipped otherwise.
"""

from __future__ import annotations

import uuid

import pytest

from console_api.features.workflow_dashboard.summary import build_summary
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("jobs", "dags", "schedules", "cost_model")

JOB_A = str(uuid.uuid4())
JOB_B = str(uuid.uuid4())
DAG = str(uuid.uuid4())
RUN_A1 = str(uuid.uuid4())  # succeeded, 10s
RUN_A2 = str(uuid.uuid4())  # failed
RUN_B1 = str(uuid.uuid4())  # succeeded, node of DAG_RUN
RUN_A3 = str(uuid.uuid4())  # queued (no start)
DAG_RUN = str(uuid.uuid4())  # held


async def _seed(db) -> None:
    await db.execute("INSERT INTO jobs_jobs (id, name) VALUES (%s, 'load_orders'), (%s, 'refresh_mv')", JOB_A, JOB_B)
    await db.execute(
        "INSERT INTO jobs_runs (id, job_id, version, state, queued_at, started_at, finished_at, error) VALUES "
        "(%s, %s, 1, 'succeeded', now() - interval '2 hours', now() - interval '2 hours', now() - interval '2 hours' + interval '10 seconds', NULL), "
        "(%s, %s, 1, 'failed', now() - interval '1 hour', now() - interval '1 hour', now() - interval '1 hour' + interval '4 seconds', 'Division by zero'), "
        "(%s, %s, 1, 'succeeded', now() - interval '30 minutes', now() - interval '30 minutes', now() - interval '30 minutes' + interval '2 seconds', NULL), "
        "(%s, %s, 1, 'queued', now() - interval '5 minutes', NULL, NULL, NULL)",
        RUN_A1,
        JOB_A,
        RUN_A2,
        JOB_A,
        RUN_B1,
        JOB_B,
        RUN_A3,
        JOB_A,
    )
    await db.execute("INSERT INTO dags_dags (id, name) VALUES (%s, 'daily_mart')", DAG)
    await db.execute(
        "INSERT INTO dags_runs (id, dag_id, version, state, started_at) VALUES (%s, %s, 1, 'held', now() - interval '20 minutes')",
        DAG_RUN,
        DAG,
    )
    await db.execute(
        "INSERT INTO dags_node_runs (dag_run_id, node_key, job_id, job_name, state, job_run_id, hold_reason, started_at) VALUES "
        "(%s, 'extract', %s, 'load_orders', 'succeeded', %s, NULL, now() - interval '20 minutes'), "
        "(%s, 'build', %s, 'refresh_mv', 'held', NULL, 'held: upstream extract failed', now() - interval '20 minutes')",
        DAG_RUN,
        JOB_A,
        RUN_B1,
        DAG_RUN,
        JOB_B,
    )
    rows = [
        # (query id, tags, cpu_s, physical bytes, internal)
        ("q-a1-1", ["console", f"run:{RUN_A1}"], 5.0, 100, False),
        ("q-a1-2", ["console", f"run:{RUN_A1}"], 2.5, 50, False),
        ("q-a1-internal", ["console-internal", f"run:{RUN_A1}"], 99.0, 999, True),
        ("q-b1", ["console", f"run:{RUN_B1}", f"dagrun:{DAG_RUN}", f"dag:{DAG}"], 1.0, 10, False),
        ("q-untagged", ["console"], 50.0, 500, False),
    ]
    for qid, tags, cpu, phys, internal in rows:
        await db.execute(
            "INSERT INTO query_events (query_id, state, internal, client_tags, cpu_s, physical_input_bytes, "
            "end_time, completed_seq) VALUES (%s, 'FINISHED', %s, %s, %s, %s, now() - interval '1 hour', "
            "nextval('query_events_completed_seq'))",
            qid,
            internal,
            tags,
            cpu,
            phys,
        )
    await db.execute("INSERT INTO cost_model_query (query_id, end_time, cost_total_usd) VALUES ('q-a1-1', now(), 0.5)")


async def test_counts_cost_and_cpu_join_by_run_tag(pg_db):
    await _seed(pg_db)
    out = await build_summary(make_ctx(db=pg_db), "24h")

    assert out["totals"]["runs"] == 5
    assert out["totals"]["by_state"] == {"succeeded": 2, "failed": 1, "queued": 1, "held": 1}
    assert out["totals"]["failed"] == 1
    assert out["by_kind"]["jobs"]["runs"] == 4
    assert out["by_kind"]["dags"]["runs"] == 1

    assert out["failing_jobs"][0]["job_name"] == "load_orders"
    assert out["failing_jobs"][0]["last_error"] == "Division by zero"

    assert out["held_workflows"][0]["dag_name"] == "daily_mart"
    assert out["held_workflows"][0]["held_nodes"] == 1
    assert out["held_nodes"][0]["node_key"] == "build"
    assert out["held_nodes"][0]["hold_reason"] == "held: upstream extract failed"

    by_name = {w["name"]: w for w in out["workflows"]}
    job_a = by_name["load_orders"]
    # internal query excluded; untagged query never attributed
    assert job_a["runs"] == 3
    assert job_a["failed"] == 1
    assert job_a["queries"] == 2
    assert job_a["cpu_s"] == pytest.approx(7.5)
    assert job_a["physical_input_bytes"] == 150
    assert job_a["cost_usd"] == pytest.approx(0.5)

    job_b = by_name["refresh_mv"]
    assert job_b["cpu_s"] == pytest.approx(1.0)
    assert job_b["cost_usd"] is None  # no cost rows for that query

    dag = by_name["daily_mart"]
    assert dag["kind"] == "dag"
    assert dag["runs"] == 1
    assert dag["cpu_s"] == pytest.approx(1.0)  # the node query via the dagrun tag, counted once
    assert dag["queries"] == 1


async def test_empty_window_renders(pg_db):
    out = await build_summary(make_ctx(db=pg_db), "1h")
    assert out["totals"]["runs"] == 0
    assert out["workflows"] == []
    assert out["failing_jobs"] == []
    assert out["schedule_misses"]["available"] is True
    assert out["cost_available"] is True
